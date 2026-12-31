"""Layer 3b-3d: tiered 3DEP roof height, FEMA NFHL flood zones, USGS seismic PGA.

Height tiers, tried in order per building:
  1. PC_3DEP_HAG_COG   Planetary Computer LiDAR surface COG minus bare-earth COG, HTTP range windows
  2. AWS_3DEP_EPT      s3://usgs-lidar-public/{project}/ept.json, only the octree nodes over the building
  3. USA_STRUCTURES_HEIGHT_FALLBACK   published HEIGHT attribute (already metres)
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import numpy as np
import planetary_computer
import rasterio
import rasterio.features
import rasterio.windows
import shapely
from shapely.geometry import Point, mapping, shape
from shapely.geometry.base import BaseGeometry

from dataselection.adapters.arcgis import ArcGisLayer
from dataselection.adapters.http import SourceError, request, request_json
from dataselection.spatial_funnel import fit_roof, projector

logger = logging.getLogger(__name__)

NOT_ROOF_CLASSES = (2, 7, 9, 18)  # ground, low noise, water, high noise


def _height(tier: str, p95: float, p50: float, std: float, uncertainty: float, detail: str) -> dict[str, Any]:
    return {"tier": tier, "p95_m": p95, "p50_m": p50, "flatness_std_m": std, "uncertainty_m": uncertainty, "detail": detail}


def _read_window(ds: rasterio.DatasetReader, area: BaseGeometry) -> tuple[np.ndarray, Any]:
    win = rasterio.windows.from_bounds(*area.bounds, transform=ds.transform).round_offsets().round_lengths(op="ceil")
    return ds.read(1, window=win), ds.window_transform(win)


class PlanetaryNdsmAdapter:
    """LiDAR surface model minus bare-earth model (PLAN 4.3, second primary option).

    The ready-made `3dep-lidar-hag` layer is not used: its ground filter (PDAL SMRF) labels wide flat roofs as ground,
    so warehouse roofs read close to 0 m. See DIAGNOSTICS.md section 4.
    """

    source = "USGS 3DEP LiDAR surface model minus seamless bare-earth DEM, via Microsoft Planetary Computer (3dep-lidar-dsm, 3dep-seamless)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], rules: dict[str, Any], sign: Callable[[str], str] = planetary_computer.sign_url):
        self.client, self.cfg, self.rules, self.sign = client, cfg, rules, sign
        self.items: list[tuple[BaseGeometry, str, str]] = []
        self.ground: list[tuple[BaseGeometry, str]] = []

    async def _search(self, collection: str, bbox: Sequence[float]) -> list[dict[str, Any]]:
        params = {"collections": collection, "bbox": ",".join(map(str, bbox)), "limit": 250}
        return (await request_json(self.client, "GET", f"{self.cfg['stac']}/search", params=params))["features"]

    async def load_items(self, bbox: Sequence[float]) -> int:
        surface, ground = await asyncio.gather(self._search(self.cfg["surface_collection"], bbox), self._search(self.cfg["ground_collection"], bbox))
        self.items = [(shape(f["geometry"]), f["assets"]["data"]["href"], f["id"]) for f in surface]
        self.ground = [(shape(f["geometry"]), f["assets"]["data"]["href"]) for f in ground if f["properties"]["gsd"] == self.cfg["ground_gsd_m"]]
        return len(self.items)

    async def height(self, building: BaseGeometry) -> dict[str, Any] | None:
        ground = next((href for area, href in self.ground if area.contains(building)), None)
        for area, href, item_id in self.items if ground else []:
            if not area.contains(building):
                continue
            try:
                hit = await asyncio.to_thread(self._read, self.sign(href), self.sign(ground), building, item_id)
            except Exception as e:  # rasterio raises many types; any failure falls through to the next tier
                logger.warning("3DEP surface read failed for %s: %r", item_id, e)
                continue
            if hit:
                return hit
        return None

    def _read(self, surface_href: str, ground_href: str, building: BaseGeometry, item_id: str) -> dict[str, Any] | None:
        with rasterio.open(surface_href) as ds:  # tiles carry a compound UTM + NAVD88 CRS that has no single EPSG code
            roof = projector(4326, ds.crs.to_wkt())(building).buffer(-self.rules["roof_erosion_m"])
            if roof.is_empty:
                return None
            z, tf = _read_window(ds, roof)
        ok = rasterio.features.geometry_mask([mapping(roof)], z.shape, tf, invert=True) & np.isfinite(z) & (z > -100)
        if ok.sum() < self.rules["min_roof_points"]:
            return None
        with rasterio.open(ground_href) as ds:  # both rasters are metres above NAVD88
            g, _ = _read_window(ds, projector(4326, ds.crs.to_wkt())(building))
        g = g[np.isfinite(g) & (g > -100)]
        if not g.size:
            return None
        row, col = np.nonzero(ok)
        p95, p50, std = fit_roof(tf.a * col.astype(float), tf.e * row.astype(float), z[ok].astype(float) - float(np.median(g)))
        return _height("PC_3DEP_HAG_COG", p95, p50, std, 1.0, f"{item_id} minus seamless DEM")


class AwsEptAdapter:
    source = "USGS 3DEP LiDAR point clouds, AWS Open Data (s3://usgs-lidar-public)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], rules: dict[str, Any], projects: Sequence[str], utm_epsg: int, max_concurrency: int = 8):
        self.client, self.cfg, self.rules, self.projects = client, cfg, rules, projects
        self.to_utm, self.utm_to_ept = projector(4326, utm_epsg), projector(utm_epsg, 3857)
        self._gate = asyncio.Semaphore(max_concurrency)
        self._json: dict[str, asyncio.Task] = {}

    async def _get(self, path: str) -> bytes:
        async with self._gate:
            return (await request(self.client, "GET", f"{self.cfg['url']}/{path}")).content

    async def _get_json(self, path: str) -> dict[str, Any]:
        """Index files are shared by every building, so each is downloaded once."""
        if path not in self._json:
            self._json[path] = asyncio.ensure_future(self._get(path))
        return json.loads(await self._json[path])

    async def _nodes(self, project: str, box: tuple[float, float, float, float]) -> list[str]:
        ept = await self._get_json(f"{project}/ept.json")
        x0, y0, _, x1, _, _ = ept["bounds"]
        side, spacing = x1 - x0, (x1 - x0) / ept["span"]
        if box[2] < x0 or box[0] > x1 or box[3] < y0 or box[1] > y0 + side:
            return []
        counts = dict(await self._get_json(f"{project}/ept-hierarchy/0-0-0-0.json"))
        found, stack = [], [(0, 0, 0, 0)]
        while stack:
            d, i, j, k = stack.pop()
            key = f"{d}-{i}-{j}-{k}"
            if counts.get(key) == -1:  # subtree lives in its own hierarchy file
                counts.update(await self._get_json(f"{project}/ept-hierarchy/{key}.json"))
            if counts.get(key, 0) <= 0:
                continue
            found.append(key)
            if spacing / 2**d <= self.cfg["target_spacing_m"]:
                continue
            half = side / 2 ** (d + 1)
            for n in range(8):
                ci, cj, ck = 2 * i + (n & 1), 2 * j + (n >> 1 & 1), 2 * k + (n >> 2 & 1)
                ax, ay = x0 + ci * half, y0 + cj * half
                if ax < box[2] and ax + half > box[0] and ay < box[3] and ay + half > box[1]:
                    stack.append((d + 1, ci, cj, ck))
        return found

    @staticmethod
    def decode(laz: bytes, box: tuple[float, float, float, float]) -> np.ndarray:
        """x, y, z, classification rows inside ``box``."""
        import laspy  # optional extra: pip install -e ".[ept]"

        las = laspy.read(io.BytesIO(laz))
        x, y = np.asarray(las.x), np.asarray(las.y)
        m = (x >= box[0]) & (x <= box[2]) & (y >= box[1]) & (y <= box[3])
        return np.column_stack([x[m], y[m], np.asarray(las.z)[m], np.asarray(las.classification)[m]])

    async def height(self, building: BaseGeometry) -> dict[str, Any] | None:
        utm = self.to_utm(building)
        roof, ring = utm.buffer(-self.rules["roof_erosion_m"]), utm.buffer(self.cfg["ground_ring_m"]).difference(utm.buffer(2.0))
        if roof.is_empty:
            return None
        roof_w, ring_w = self.utm_to_ept(roof), self.utm_to_ept(ring)
        box = ring_w.bounds
        for project in self.projects:
            try:
                nodes = await self._nodes(project, box)
                blobs = await asyncio.gather(*(self._get(f"{project}/ept-data/{n}.laz") for n in nodes))
                parts = [await asyncio.to_thread(self.decode, b, box) for b in blobs]
            except ImportError:
                logger.warning("laspy not installed; AWS_3DEP_EPT tier skipped")
                return None
            except SourceError as e:
                logger.warning("EPT %s unavailable: %s", project, e)
                continue
            hit = self.summarise(np.vstack(parts), roof_w, ring_w, project) if parts else None
            if hit:
                return hit
        return None

    def summarise(self, pts: np.ndarray, roof: BaseGeometry, ring: BaseGeometry, project: str) -> dict[str, Any] | None:
        cls = pts[:, 3]
        ground = pts[(cls == 2) & shapely.contains_xy(ring, pts[:, 0], pts[:, 1])]
        on_roof = pts[~np.isin(cls, NOT_ROOF_CLASSES) & shapely.contains_xy(roof, pts[:, 0], pts[:, 1])]
        if len(on_roof) < self.rules["min_roof_points"] or len(ground) < 10:
            return None
        p95, p50, std = fit_roof(on_roof[:, 0], on_roof[:, 1], on_roof[:, 2] - np.median(ground[:, 2]))
        return _height("AWS_3DEP_EPT", p95, p50, std, 0.3, project)


class HeightResolver:
    """Runs the three tiers in order. ``None`` means no source knows this building's height."""

    def __init__(self, hag: PlanetaryNdsmAdapter, ept: AwsEptAdapter):
        self.hag, self.ept = hag, ept

    async def resolve(self, building: BaseGeometry, height_attr_m: float | None) -> dict[str, Any] | None:
        hit = await self.hag.height(building) or await self.ept.height(building)
        if hit:
            return hit
        if height_attr_m:
            return _height("USA_STRUCTURES_HEIGHT_FALLBACK", height_attr_m, height_attr_m, 0.0, 1.5, "HEIGHT attribute (m)")
        return None


class NfhlAdapter:
    """Downloads the area's flood map once and tests buildings locally; FEMA drops per-building query bursts."""

    source = "FEMA National Flood Hazard Layer"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any]):
        self.layer = ArcGisLayer(client, cfg["url"], cfg["chunk_size"], cfg["max_concurrency"])
        self._rows: list[dict[str, Any]] = []
        self._tree = shapely.STRtree([])

    async def fetch(self, bbox: Sequence[float]) -> list[dict[str, Any]]:
        rows = await self.layer.fetch(await self.layer.object_ids(bbox=bbox), ["FLD_ZONE", "ZONE_SUBTY"])
        return [
            {"zone": (r["properties"]["FLD_ZONE"] or "").strip(), "subtype": (r["properties"]["ZONE_SUBTY"] or "").strip(),
             "geometry": shapely.make_valid(shape(r["geometry"]))}
            for r in rows if r["geometry"]
        ]

    def index(self, rows: list[dict[str, Any]]) -> None:
        self._rows, self._tree = rows, shapely.STRtree([r["geometry"] for r in rows])

    def zones(self, building: BaseGeometry) -> list[dict[str, str]]:
        """Every flood zone the footprint touches. An empty list means unmapped, not safe."""
        hits = sorted(self._tree.query(building, predicate="intersects"))
        return [{"zone": self._rows[i]["zone"], "subtype": self._rows[i]["subtype"]} for i in hits]


class SeismicAdapter:
    source = "USGS Seismic Design Web Service (ASCE 7-16 mapped MCE_G PGA)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any]):
        self.client, self.url = client, cfg["url"]

    async def pga_g(self, point: Point) -> float:
        data = await request_json(self.client, "GET", self.url, params={
            "latitude": round(point.y, 5), "longitude": round(point.x, 5), "riskCategory": "II", "siteClass": "D", "title": "site",
        })
        return float(data["response"]["data"]["pga"])
