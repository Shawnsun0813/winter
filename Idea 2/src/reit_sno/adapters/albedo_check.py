"""P1: did a dark roof turn white? Sentinel-2 L2A brightness over the mapped roof of a large box."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import shapely
from pydantic import BaseModel
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.windows import Window, from_bounds
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from reit_sno.adapters.http import PoliteClient
from reit_sno.models import RoofCheck

logger = logging.getLogger(__name__)

BANDS = ("blue", "green", "red", "nir")
OFFSET_FROM_BASELINE = 4.0  # ESA shifts reflectance by -0.1 from processing baseline 04.00 (January 2022)
GDAL_OPTIONS = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_TIMEOUT": "20", "GDAL_HTTP_MAX_RETRY": "2"}


class AlbedoConfig(BaseModel):
    min_box_sqft: float
    stac_search_url: str
    collection: str
    assets: dict[str, str]
    max_scene_cloud_pct: float
    coefficients: dict[str, float]
    dark_max: float
    white_min: float
    sustained_passes: int
    min_temp_c: float
    erosion_m: float
    clear_scl: list[int]
    min_clear_share: float


class PixelsNeedLogin(RuntimeError):
    """The catalogue is public but the image files are not. The constitution bans going behind a login."""


def broadband_albedo(bands: dict[str, np.ndarray], coefficients: dict[str, float]) -> np.ndarray:
    return sum(coefficients[name] * bands[name] for name in BANDS)


def find_white_step(series: Sequence[tuple[date, float]], config: AlbedoConfig) -> date | None:
    """First of `sustained_passes` white passes in a row that come after as many dark passes."""
    need, dark = config.sustained_passes, 0
    ordered = sorted(series)
    for i, (day, value) in enumerate(ordered):
        run = [v for _, v in ordered[i : i + need]]
        if dark >= need and len(run) == need and min(run) >= config.white_min:
            return day
        dark += value <= config.dark_max
    return None


def reflectance_scale(item: dict[str, Any], asset: dict[str, Any]) -> tuple[float, float]:
    """(scale, offset) for one band. Some mirrors have already applied the offset to the pixels."""
    band = (asset.get("raster:bands") or [{}])[0]
    scale = asset.get("raster:scale") or band.get("scale") or 0.0001
    if item["properties"].get("earthsearch:boa_offset_applied") is True:
        return scale, 0.0
    offset = asset.get("raster:offset", band.get("offset"))
    if offset is None:
        baseline = item["properties"].get("s2:processing_baseline") or item["properties"].get("processing:version") or 0
        offset = -0.1 if float(baseline) >= OFFSET_FROM_BASELINE else 0.0
    return scale, offset


class BuildingFootprintAdapter:
    """NYC building outlines (Socrata), looked up by building number."""

    def __init__(self, http: PoliteClient) -> None:
        self._http = http

    async def outline(self, url: str, building_id: str) -> BaseGeometry:
        rows = (await self._http.get(url, {"$where": f"bin='{building_id}'", "$limit": 5})).json()
        if len(rows) != 1:
            raise RuntimeError(f"expected one outline for building {building_id}, got {len(rows)}")
        return shape(rows[0]["the_geom"])


class SentinelAlbedoAdapter:
    def __init__(
        self, http: PoliteClient, config: AlbedoConfig, parallel_reads: int = 16, cache_path: Path | None = None
    ) -> None:
        self._cache_path = cache_path
        self._http = http
        self._config = config
        self._gate = asyncio.Semaphore(parallel_reads)

    async def passes(self, roof: BaseGeometry, start: date, end: date) -> list[dict[str, Any]]:
        """Every catalogued pass under the scene cloud limit, one per day, oldest first."""
        body: dict[str, Any] | None = {
            "collections": [self._config.collection], "limit": 100,
            "intersects": {"type": "Point", "coordinates": [roof.centroid.x, roof.centroid.y]},
            "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lte": self._config.max_scene_cloud_pct}},
        }
        url, items = self._config.stac_search_url, {}
        while body is not None:
            page = (await self._http.request("POST", url, json=body)).json()
            for item in page["features"]:
                items[item["properties"]["datetime"][:10]] = item
            link = next((x for x in page.get("links", []) if x["rel"] == "next"), None)
            body = {**body, **link.get("body", {})} if link and page["features"] else None
            url = link["href"] if link else url
        return [items[day] for day in sorted(items)]

    def _read(self, item: dict[str, Any], roof: BaseGeometry) -> float | None:
        """Mean albedo over the clear roof pixels, or None when the roof is clouded."""
        config, bands = self._config, {}
        with rasterio.Env(**GDAL_OPTIONS):
            # The small cloud mask comes first: a clouded roof needs no further downloads.
            with rasterio.open(item["assets"][config.assets["scl"]]["href"]) as src:
                to_grid = Transformer.from_crs(4326, src.crs, always_xy=True)
                inner = shapely.transform(roof, to_grid.transform, interleaved=False).buffer(-config.erosion_m)
                exact = from_bounds(*inner.bounds, src.transform)
                col, row = math.floor(exact.col_off), math.floor(exact.row_off)
                window = Window(col, row, math.ceil(exact.col_off + exact.width) - col, math.ceil(exact.row_off + exact.height) - row)
                bounds = src.window_bounds(window)
                scl = np.kron(src.read(1, window=window), np.ones((2, 2)))  # 20 m classes on the 10 m grid
            grid = from_origin(bounds[0], bounds[3], 10, 10)
            mask = geometry_mask([inner], scl.shape, grid, invert=True)
            clear = mask & np.isin(scl, config.clear_scl)
            if not mask.any() or clear.sum() / mask.sum() < config.min_clear_share:
                return None
            for name in BANDS:
                asset = item["assets"][config.assets[name]]
                with rasterio.open(asset["href"]) as src:
                    raw = src.read(1, window=from_bounds(*bounds, src.transform)).astype(float)
                scale, offset = reflectance_scale(item, asset)
                clear &= raw > 0  # 0 means no data
                bands[name] = raw * scale + offset
        return float(np.mean(broadband_albedo(bands, config.coefficients)[clear])) if clear.any() else None

    async def series(self, items: list[dict[str, Any]], roof: BaseGeometry) -> tuple[list[tuple[date, float]], int]:
        """(clear passes with their albedo, number of passes that could not be read)."""
        wanted = [item["assets"][key] for item in items for key in self._config.assets.values()]
        if any(asset.get("auth:refs") or asset["href"].startswith("s3://") for asset in wanted):
            raise PixelsNeedLogin(f"{self._config.stac_search_url} lists the images but its files need an account")

        # A past image never changes, so its reading is kept. Another roof or other settings get their own key.
        path = self._cache_path
        saved: dict[str, float | None] = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {}
        setup = hashlib.sha256((roof.wkt + self._config.model_dump_json()).encode()).hexdigest()[:12]

        async def one(item: dict[str, Any]) -> tuple[date, float | None] | None:
            day = date.fromisoformat(item["properties"]["datetime"][:10])
            key = f"{setup}|{item.get('id')}"
            if path and key in saved:
                return day, saved[key]
            async with self._gate:
                try:
                    saved[key] = await asyncio.to_thread(self._read, item, roof)
                    return day, saved[key]
                except rasterio.errors.RasterioError as exc:
                    logger.warning("satellite pass %s could not be read: %r", day, exc)
                    return None

        done = await asyncio.gather(*(one(item) for item in items))
        if path:
            path.write_text(json.dumps(saved), encoding="utf-8")
        return [(d[0], d[1]) for d in done if d and d[1] is not None], sum(d is None for d in done)

    async def check(self, roof: BaseGeometry, start: date, end: date, tmin_c: dict[date, float]) -> RoofCheck:
        items = await self.passes(roof, start, end)
        warm_items = [i for i in items if tmin_c.get(date.fromisoformat(i["properties"]["datetime"][:10]), -99.0) > self._config.min_temp_c]
        try:
            warm, unreadable = await self.series(warm_items or items[:1], roof)
        except PixelsNeedLogin as exc:
            return RoofCheck(status="PIXELS_NEED_LOGIN", passes_listed=len(items), note=str(exc))
        warm = sorted(warm) if warm_items else []
        step = find_white_step(warm, self._config)
        values = [value for _, value in warm]
        if len(warm) < 2 * self._config.sustained_passes:
            status, note = "TOO_FEW_PASSES", "not enough clear, frost-free passes to judge"
        else:
            status = "STEP_FOUND" if step else "NO_STEP"
            note = f"{len(items) - len(warm_items)} cold passes skipped; {len(warm_items) - len(warm) - unreadable} clouded; {unreadable} unreadable"
        return RoofCheck(
            status=status, step_date=step, passes_listed=len(items), passes_used=len(warm), note=note,
            albedo_first=round(float(np.median(values[:3])), 3) if values else None,
            albedo_last=round(float(np.median(values[-3:])), 3) if values else None,
            albedo_max=round(max(values), 3) if values else None, series=warm,
        )
