"""Minimal ArcGIS REST client: metadata first, returnIdsOnly=true, then 500-ID chunked POSTs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

import httpx

from dataselection.adapters.http import request_json

logger = logging.getLogger(__name__)


class ArcGisLayer:
    def __init__(self, client: httpx.AsyncClient, url: str, chunk_size: int = 500, max_concurrency: int = 6):
        self.client, self.url, self.chunk_size = client, url.rstrip("/"), chunk_size
        self._gate = asyncio.Semaphore(max_concurrency)

    async def metadata(self) -> dict[str, Any]:
        return await request_json(self.client, "GET", self.url, params={"f": "pjson"})

    async def _post(self, data: dict[str, Any]) -> dict[str, Any]:
        async with self._gate:
            return await request_json(self.client, "POST", f"{self.url}/query", data=data)

    async def object_ids(self, where: str = "1=1", bbox: Sequence[float] | None = None) -> list[int]:
        spatial = {} if bbox is None else {
            "geometry": ",".join(map(str, bbox)), "geometryType": "esriGeometryEnvelope", "inSR": 4326, "spatialRel": "esriSpatialRelIntersects",
        }
        r = await self._post({"where": where, "returnIdsOnly": "true", "f": "json", **spatial})
        return sorted(r.get("objectIds") or [])

    async def fetch(self, ids: Sequence[int], out_fields: Sequence[str], geometry: bool = True) -> list[dict[str, Any]]:
        """Rows as ``{"properties": ..., "geometry": GeoJSON | None}``."""

        async def one(chunk: Sequence[int]) -> list[dict[str, Any]]:
            data = {"objectIds": ",".join(map(str, chunk)), "outFields": ",".join(out_fields), "outSR": 4326}
            if geometry:
                return (await self._post({**data, "f": "geojson"}))["features"]
            r = await self._post({**data, "f": "json", "returnGeometry": "false"})
            return [{"properties": f["attributes"], "geometry": None} for f in r["features"]]

        chunks = [ids[i : i + self.chunk_size] for i in range(0, len(ids), self.chunk_size)]
        rows = [row for part in await asyncio.gather(*(one(c) for c in chunks)) for row in part]
        if len(rows) != len(ids):
            logger.warning("%s returned %d of %d requested rows", self.url, len(rows), len(ids))
        return rows
