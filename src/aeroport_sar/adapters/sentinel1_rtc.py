"""Sentinel-1 RTC radar brightness of parking aprons, from Microsoft Planetary Computer (no key)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import planetary_computer
from shapely.geometry import Polygon, mapping
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from aeroport_sar.engine import SarReading, mean_linear_power
from orbital_core.geometry import compute_sar_polygon_enl_and_se_db, erode_geometry_meters
from orbital_core.http_client import describe_error, request
from orbital_core.stac_window import read_cog_window

logger = logging.getLogger(__name__)
ATTRIBUTION = "Contains modified Copernicus Sentinel-1 data, RTC by Catalyst via Microsoft Planetary Computer (CC BY 4.0)"
NODATA = -32768.0


class Sentinel1RtcAdapter:
    def __init__(
        self, client: httpx.AsyncClient, config: dict[str, Any], cache_dir: Path | None = None,
        sign: Callable[[str], str] = planetary_computer.sign,
    ):
        self.client, self.cfg, self.cache_dir, self.sign = client, config, cache_dir, sign
        self._pool = ThreadPoolExecutor(int(config["read_concurrency"]), thread_name_prefix="sar")

    def net_apron(self, rings: list[list[list[float]]]) -> tuple[BaseGeometry, float, float]:
        """(apron shrunk inward, equivalent looks, speckle error in dB). Looks = 0 when nothing is left."""
        apron = unary_union([Polygon(r).buffer(0) for r in rings])
        net, area = erode_geometry_meters(apron, float(self.cfg["erosion_m"]))
        if area <= 0:
            return net, 0.0, 0.0
        return net, *compute_sar_polygon_enl_and_se_db(area, float(self.cfg["cell_area_m2"]), float(self.cfg["single_pixel_enl"]))

    async def search(self, geom: BaseGeometry, start: date, end: date) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"collections": [self.cfg["collection"]], "intersects": mapping(geom),
                                "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z", "limit": 500}
        items: list[dict[str, Any]] = []
        while True:
            page = (await request(self.client, "POST", self.cfg["stac_url"], json=body)).json()
            items += page.get("features", [])
            following = next((k for k in page.get("links", []) if k.get("rel") == "next"), None)
            if not following or not page.get("features"):
                return items
            body = {**body, **following.get("body", {})}

    @staticmethod
    def group_by_pass(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """One pass is cut into slices, and an apron near a cut can appear in two of them."""
        groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
        for item in items:
            q = item["properties"]
            groups[(q["platform"], q["sat:absolute_orbit"], q["sat:orbit_state"], q["sat:relative_orbit"])].append(item)
        return sorted(groups.values(), key=lambda g: g[0]["properties"]["datetime"])

    def _read_pass(self, site_id: str, group: list[dict[str, Any]], net: BaseGeometry, enl: float, se_db: float) -> SarReading:
        best: tuple[float | None, float] = (None, 0.0)
        chosen, warnings = group[0], []
        for item in (i for i in group if "vv" in i["assets"]):
            read = read_cog_window(self.sign(item["assets"]["vv"]["href"]), net, {"apron": net}, int(self.cfg["max_window_bytes"]))
            warnings += read.warnings
            if read.data is not None:
                value = mean_linear_power(read.data, read.masks["apron"], NODATA)
                if value[1] > best[1]:
                    best, chosen = value, item
        q = chosen["properties"]
        event = datetime.fromisoformat(q["datetime"].replace("Z", "+00:00"))
        return SarReading(
            site_id=site_id, item_id=chosen["id"], platform=q["platform"], orbit_state=q["sat:orbit_state"],
            relative_orbit=q["sat:relative_orbit"], event_time_utc=event,
            knowledge_time_utc=event + timedelta(hours=float(self.cfg["publication_latency_hours"])),
            source_attribution=ATTRIBUTION, enl=enl, speckle_se_db=se_db, valid_share=best[1], gamma0_vv_linear=best[0],
            is_valid=best[0] is not None, warnings=[] if best[0] is not None else warnings or ["no_vv_pixels_over_apron"],
        )

    async def fetch(self, site_id: str, rings: list, start: date, end: date) -> tuple[list[SarReading], list[str]]:
        """Every pass over the apron. Dates before the archive start are never requested."""
        net, enl, se_db = self.net_apron(rings)
        if enl < float(self.cfg["min_enl"]):
            return [], [f"apron_too_small_for_radar: {enl:.0f} looks, {float(self.cfg['min_enl']):.0f} needed"]
        start = max(start, date.fromisoformat(str(self.cfg["archive_start"])))
        reading_settings = {k: self.cfg[k] for k in ("collection", "erosion_m", "cell_area_m2", "single_pixel_enl", "publication_latency_hours")}
        key = json.dumps([rings, str(start), str(end), reading_settings], default=str, sort_keys=True)
        cache = self.cache_dir / f"sar_{site_id}_{hashlib.sha256(key.encode()).hexdigest()[:10]}.parquet" if self.cache_dir else None
        if cache and cache.exists():
            return [SarReading.model_validate_json(r) for r in pd.read_parquet(cache)["json"]], []
        try:
            groups = self.group_by_pass(await self.search(net, start, end))
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.warning("%s: Sentinel-1 search failed: %s", site_id, describe_error(exc))
            return [], [f"stac_search_failed: {describe_error(exc)}"]
        loop = asyncio.get_running_loop()
        readings = list(await asyncio.gather(*(loop.run_in_executor(self._pool, self._read_pass, site_id, g, net, enl, se_db) for g in groups)))
        failed = sum(any("window_read_failed" in w for w in r.warnings) for r in readings)
        if cache and readings and not failed:
            cache.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"json": [r.model_dump_json() for r in readings]}).to_parquet(cache, index=False)
        return readings, [f"radar_reads_failed: {failed} of {len(readings)}"] if failed else []
