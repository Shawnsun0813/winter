"""Sentinel-2 L2A SWIR heat around one furnace, from Element84 Earth Search (no key)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry

from orbital_core.geometry import buffer_point_meters, build_annular_ring_meters, build_square_meters
from orbital_core.stac_window import WindowRead, read_cog_window
from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import EngineParams, S2Pass, compute_core_heat, ring_clear_ratio, to_reflectance

logger = logging.getLogger(__name__)
ATTRIBUTION = "Contains modified Copernicus Sentinel-2 data via Element84 Earth Search"
BANDS = {"b12": "swir22", "b11": "swir16", "b8a": "nir08"}
SAME_PASS_GAP = timedelta(minutes=10)
CACHE_VERSION = 3  # raise when the per-pass maths changes
SETTLED_DAYS = 3  # newer passes may still be published, so they are not cached


class Sentinel2SwirAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        params: EngineParams,
        s2_config: dict[str, Any],
        cache_dir: Path | None = None,
        today: date | None = None,
    ):
        self.client, self.params, self.cfg = client, params, s2_config
        self.cache_dir, self.today = cache_dir, today
        # Reads wait on the network, not the CPU, so more threads than cores is fine.
        self._pool = ThreadPoolExecutor(int(s2_config["read_concurrency"]), thread_name_prefix="cog")
        raw = os.getenv("ORBITAL_RAW_CACHE")  # optional folder that keeps pixel windows
        self.raw_cache = Path(raw) if raw else None

    def _cache_path(self, site_id: str, *key: Any) -> Path | None:
        """Cache file name changes whenever the place, dates or optical settings change."""
        if self.cache_dir is None:
            return None
        settings = [self.params.sentinel2.model_dump(), self.params.optical.model_dump(), self.cfg]
        digest = hashlib.sha256(json.dumps([CACHE_VERSION, key, settings], default=str, sort_keys=True).encode()).hexdigest()
        return self.cache_dir / f"s2_{site_id}_{digest[:10]}.parquet"

    async def search(self, geom: BaseGeometry, start: date, end: date) -> list[dict[str, Any]]:
        body: dict[str, Any] = {
            "collections": [self.cfg["collection"]],
            "intersects": mapping(geom),
            "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
            "limit": 100,
        }
        url, items = self.cfg["stac_url"], []
        while True:
            page = (await request(self.client, "POST", url, json=body)).json()
            items += page.get("features", [])
            following = next((k for k in page.get("links", []) if k.get("rel") == "next"), None)
            if not following or not page.get("features"):
                return items
            url, body = following["href"], {**body, **following.get("body", {})}

    @staticmethod
    def group_by_pass(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """One satellite pass can appear as several tiles or re-processings. Newest version first."""
        when = lambda i: datetime.fromisoformat(i["properties"]["datetime"].replace("Z", "+00:00"))
        groups: list[list[dict[str, Any]]] = []
        for item in sorted(items, key=lambda i: (i["id"][:3], when(i))):
            last = groups[-1][-1] if groups else None
            if last and last["id"][:3] == item["id"][:3] and when(item) - when(last) <= SAME_PASS_GAP:
                groups[-1].append(item)
            else:
                groups.append([item])
        for group in groups:
            group.sort(key=lambda i: str(i["properties"].get("s2:sequence", "0")), reverse=True)
        return sorted(groups, key=lambda g: when(g[0]))

    async def _read(self, href: str, extent: BaseGeometry, geoms: dict, budget: int) -> WindowRead:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, read_cog_window, href, extent, geoms, budget)

    async def read_pass(
        self, site_id: str, group: list[dict[str, Any]], core: BaseGeometry, ring: BaseGeometry
    ) -> S2Pass:
        extent, geoms = ring.union(core).convex_hull, {"core": core, "ring": ring}
        budget = int(self.cfg["max_window_bytes"])
        max_gap = float(self.cfg["max_core_nodata_ratio"])
        item, scl, warnings = group[0], None, []
        for candidate in group:
            if candidate["assets"]["scl"]["href"].startswith("s3://"):  # listed, but only in the paid archive
                warnings.append(f"no_open_file: {candidate['id']}")
                continue
            read = await self._read(candidate["assets"]["scl"]["href"], extent, geoms, budget)
            if read.data is not None and read.nodata_ratio <= max_gap:
                item, scl = candidate, read
                break
            warnings += read.warnings or [f"tile_covers_only_part: {candidate['id']}"]
        props = item["properties"]
        event = datetime.fromisoformat(props["datetime"].replace("Z", "+00:00"))
        base = dict(
            site_id=site_id,
            item_id=item["id"],
            event_time_utc=event,
            knowledge_time_utc=event + timedelta(hours=float(self.cfg["publication_latency_hours"])),
            source_attribution=ATTRIBUTION,
        )
        if scl is None:
            return S2Pass(**base, ring_clear_ratio=0.0, is_clear=False, is_valid=False, warnings=warnings)
        p = self.params.sentinel2
        clear_ratio = ring_clear_ratio(scl.data, scl.masks["ring"], p)
        if clear_ratio < p.ring_clear_min:
            return S2Pass(**base, ring_clear_ratio=clear_ratio, is_clear=False)
        used = scl.decoded_bytes
        reads = await asyncio.gather(
            *(self._read(item["assets"][a]["href"], extent, geoms, budget - used) for a in BANDS.values())
        )
        used += sum(r.decoded_bytes for r in reads)
        if any(not r.is_valid for r in reads) or used > budget:
            problems = [w for r in reads for w in r.warnings] or [f"pass_over_budget: {used} bytes"]
            return S2Pass(**base, ring_clear_ratio=clear_ratio, is_clear=False, is_valid=False, warnings=problems)
        applied = bool(props.get("earthsearch:boa_offset_applied", False))
        baseline = float(props.get("s2:processing_baseline", 0.0))
        bands = {k: to_reflectance(r.data, baseline, applied, p) for k, r in zip(BANDS, reads)}
        core_mask, ring_mask = reads[0].masks["core"], reads[0].masks["ring"]
        if self.raw_cache:
            self.raw_cache.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                self.raw_cache / f"{site_id}__{item['id']}.npz",
                scl=scl.data, core=core_mask, ring=ring_mask,
                **{k: v.astype("float32") for k, v in bands.items()},
            )
        heat = compute_core_heat(bands["b12"], bands["b11"], bands["b8a"], core_mask, ring_mask, self.params.optical)
        return S2Pass(**base, ring_clear_ratio=clear_ratio, is_clear=True, **heat)

    async def fetch(
        self, site_id: str, lat: float, lon: float, core_size_m: float, start: date, end: date, shape: str = "circle"
    ) -> tuple[list[S2Pass], list[str]]:
        """Every pass over the site, cloudy ones included. Returns (passes, warnings).

        core_size_m is a radius for shape="circle" and a side length for shape="square".
        """
        cache = self._cache_path(site_id, lat, lon, core_size_m, start, end, shape)
        if cache and cache.exists():
            rows = pd.read_parquet(cache)["json"]
            return [S2Pass.model_validate_json(r) for r in rows], []
        build_core = {"circle": buffer_point_meters, "square": build_square_meters}[shape]
        core = build_core(lon, lat, core_size_m)
        ring = build_annular_ring_meters(core, float(self.cfg["ring_inner_m"]), float(self.cfg["ring_outer_m"]))
        try:
            items = await self.search(ring.convex_hull, start, end)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("%s: Sentinel-2 search failed: %s", site_id, describe_error(exc))
            return [], [f"stac_search_failed: {describe_error(exc)}"]
        groups = self.group_by_pass(items)
        passes = await asyncio.gather(*(self.read_pass(site_id, g, core, ring) for g in groups))
        settled = self.today is not None and (self.today - end).days > SETTLED_DAYS
        if cache and passes and settled and not any("window_read_failed" in w for p in passes for w in p.warnings):
            cache.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"json": [p.model_dump_json() for p in passes]}).to_parquet(cache, index=False)
        return list(passes), [] if groups else ["no_sentinel2_passes_found"]
