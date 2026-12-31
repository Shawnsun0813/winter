"""Layer 5 inputs: EPA AirData background PM2.5 / NO2, NCES K-12 schools, HIFLD hospitals."""

from __future__ import annotations

import io
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from dataselection.adapters.arcgis import ArcGisLayer
from dataselection.adapters.http import request
from dataselection.spatial_funnel import nearest_site

logger = logging.getLogger(__name__)
POLLUTANTS = {"pm25": (88101, "PM25 Annual 2024"), "no2": (42602, "NO2 Annual 1971")}


class AirDataAdapter:
    source = "EPA AQS AirData annual concentration by monitor"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], cache_dir: Path | None):
        self.client, self.cfg, self.cache_dir = client, cfg, cache_dir
        self.monitors: dict[str, list[dict[str, Any]]] = {}

    async def load(self) -> None:
        frames = []
        for year in self.cfg["years"]:
            name = f"annual_conc_by_monitor_{year}.zip"
            path = self.cache_dir / f"aqs_{name}" if self.cache_dir else None
            if path and path.exists():
                blob = path.read_bytes()
            else:
                blob = (await request(self.client, "GET", f"{self.cfg['url']}/{name}", timeout=180.0)).content
                if path:
                    path.write_bytes(blob)
            frames.append(pd.read_csv(io.BytesIO(blob), compression="zip", low_memory=False))
        df = pd.concat(frames)
        for key, (code, standard) in POLLUTANTS.items():
            sub = df[(df["Parameter Code"] == code) & (df["Pollutant Standard"] == standard)]
            self.monitors[key] = [
                {"lat": r["Latitude"], "lon": r["Longitude"], "year": int(r["Year"]), "value": float(r["Arithmetic Mean"]),
                 "name": str(r["Local Site Name"]), "complete": r["Completeness Indicator"] == "Y"}
                for _, r in sub.iterrows()
            ]

    def nearest(self, pollutant: str, lat: float, lon: float) -> dict[str, Any] | None:
        """Newest year with a monitor in range wins; distance is reported so it is never mistaken for on-site data."""
        for year in self.cfg["years"]:
            rows = [m for m in self.monitors[pollutant] if m["year"] == year]
            if rows:
                site, km = nearest_site(lat, lon, rows)
                if km <= self.cfg["max_monitor_km"]:
                    return {**site, "distance_m": km * 1000.0}
        logger.warning("no %s monitor within %s km", pollutant, self.cfg["max_monitor_km"])
        return None


class _PointLayer:
    def __init__(self, client: httpx.AsyncClient, url: str, fields: Sequence[str], where: str = "1=1"):
        self.layer, self.fields, self.where = ArcGisLayer(client, url), fields, where

    async def points(self, bbox: Sequence[float]) -> list[dict[str, Any]]:
        rows = await self.layer.fetch(await self.layer.object_ids(self.where, bbox), self.fields, geometry=False)
        name, lat, lon = self.fields[:3]
        return [{"name": p[name], "lat": float(p[lat]), "lon": float(p[lon])} for p in (r["properties"] for r in rows)]


class NcesSchoolAdapter:
    source = "NCES EDGE public (2024-25) and private (2023-24) K-12 school locations"

    def __init__(self, client: httpx.AsyncClient, public: dict[str, Any], private: dict[str, Any]):
        self._layers = [_PointLayer(client, c["url"], ["NAME", "LAT", "LON"]) for c in (public, private)]

    async def points(self, bbox: Sequence[float]) -> list[dict[str, Any]]:
        return [p for layer in self._layers for p in await layer.points(bbox)]


class HifldHospitalAdapter:
    source = "HIFLD Hospitals (FEMA RAPT mirror)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any]):
        self._layer = _PointLayer(client, cfg["url"], ["NAME", "LATITUDE", "LONGITUDE"], "STATUS = 'OPEN'")

    async def points(self, bbox: Sequence[float]) -> list[dict[str, Any]]:
        return await self._layer.points(bbox)
