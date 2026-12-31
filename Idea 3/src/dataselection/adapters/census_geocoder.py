"""US Census geocoder: city / county name for a coordinate, so a reader can place the site."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from dataselection.adapters.http import SourceError, request_json

logger = logging.getLogger(__name__)


class CensusPlaceAdapter:
    source = "US Census Bureau Geocoder"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any]):
        self.client, self.url = client, cfg["url"]

    async def place(self, lat: float, lon: float) -> str:
        try:
            r = await request_json(self.client, "GET", self.url, params={
                "x": lon, "y": lat, "benchmark": "Public_AR_Current", "vintage": "Current_Current",
                "layers": "Incorporated Places,Counties", "format": "json",
            })
        except SourceError as e:
            logger.warning("place lookup failed: %s", e)
            return ""
        g = r["result"]["geographies"]
        names = [g[k][0]["BASENAME" if k == "Incorporated Places" else "NAME"] for k in ("Incorporated Places", "Counties") if g.get(k)]
        return ", ".join(names)
