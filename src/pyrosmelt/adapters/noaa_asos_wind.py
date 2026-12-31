"""Hourly wind: nearest airport ASOS/METAR (via the Iowa Environmental Mesonet), else Open-Meteo ERA5."""
from __future__ import annotations

import asyncio
import io
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import WindHour

logger = logging.getLogger(__name__)
IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
METEO_URL = "https://archive-api.open-meteo.com/v1/archive"
ASOS_ATTRIBUTION = "NOAA/NWS ASOS and METAR reports via Iowa Environmental Mesonet"
ERA5_ATTRIBUTION = "Open-Meteo.com ERA5 reanalysis (CC BY 4.0)"


class NoaaAsosWindAdapter:
    def __init__(self, client: httpx.AsyncClient, cache_dir: Path, wind_config: dict):
        self.client, self.cache_dir, self.cfg = client, cache_dir, wind_config
        self._one_at_a_time = asyncio.Lock()  # IEM throttles parallel requests

    def parse_asos(self, text: str) -> pd.DataFrame:
        """Vector-average each clock hour, so gusty direction changes do not cancel wrongly."""
        table = pd.read_csv(io.StringIO(text), na_values=["M", "T"])
        table = table.dropna(subset=["sknt", "drct"])
        speed = table.sknt.astype(float) * float(self.cfg["knots_to_ms"])
        rad = np.radians(table.drct.astype(float))
        hour = pd.to_datetime(table.valid, utc=True).dt.floor("h")
        parts = pd.DataFrame({"hour": hour, "u": speed * np.sin(rad), "v": speed * np.cos(rad), "speed": speed})
        mean = parts.groupby("hour", as_index=False).mean()
        mean["wind_from_deg"] = np.degrees(np.arctan2(mean.u, mean.v)) % 360.0
        return mean[["hour", "speed", "wind_from_deg"]]

    @staticmethod
    def parse_era5(payload: dict) -> pd.DataFrame:
        hourly = payload["hourly"]
        table = pd.DataFrame(
            {
                "hour": pd.to_datetime(hourly["time"], utc=True),
                "speed": hourly["wind_speed_10m"],
                "wind_from_deg": hourly["wind_direction_10m"],
            }
        )
        return table.dropna()

    async def _asos(self, station: str, start: date, end: date) -> pd.DataFrame:
        stop = end + timedelta(days=1)
        query = [
            ("station", station), ("data", "sknt"), ("data", "drct"),
            ("year1", start.year), ("month1", start.month), ("day1", start.day),
            ("year2", stop.year), ("month2", stop.month), ("day2", stop.day),
            ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"), ("report_type", 3), ("report_type", 4),
        ]
        async with self._one_at_a_time:
            response = await request(self.client, "GET", IEM_URL, params=query)
            await asyncio.sleep(float(self.cfg.get("asos_pause_s", 1.0)))
        return self.parse_asos(response.text)

    async def _era5(self, lat: float, lon: float, start: date, end: date) -> pd.DataFrame:
        query = {
            "latitude": lat, "longitude": lon, "start_date": str(start), "end_date": str(end),
            "hourly": "wind_speed_10m,wind_direction_10m", "wind_speed_unit": "ms", "timezone": "GMT",
        }
        return self.parse_era5((await request(self.client, "GET", METEO_URL, params=query)).json())

    async def fetch(
        self, site_id: str, lat: float, lon: float, station: str | None, start: date, end: date
    ) -> tuple[dict[datetime, WindHour], list[str]]:
        warnings: list[str] = []
        plans = ([("asos", station)] if station else []) + [("era5", f"{lat:.3f}_{lon:.3f}")]
        for kind, name in plans:
            cache = self.cache_dir / f"wind_{kind}_{name}_{start}_{end}.parquet"
            try:
                if cache.exists():
                    table = pd.read_parquet(cache)
                else:
                    call = self._asos(name, start, end) if kind == "asos" else self._era5(lat, lon, start, end)
                    table = await call
                    if table.empty:
                        raise ValueError("no wind rows returned")
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    table.to_parquet(cache, index=False)
            except (httpx.HTTPError, ValueError, KeyError, AttributeError) as exc:
                warnings.append(f"wind_{kind}_failed: {describe_error(exc)}")
                logger.warning("%s: %s", site_id, warnings[-1])
                continue
            lag = timedelta(hours=float(self.cfg[f"{kind}_publication_latency_hours"]) + 1)
            source = ASOS_ATTRIBUTION if kind == "asos" else ERA5_ATTRIBUTION
            rows = {}
            for r in table.itertuples():
                when = r.hour.to_pydatetime()
                rows[when] = WindHour(
                    site_id=site_id, station_id=f"{kind}:{name}", event_time_utc=when, knowledge_time_utc=when + lag,
                    source_attribution=source, wind_speed_ms=float(r.speed), wind_from_deg=float(r.wind_from_deg),
                )
            return rows, warnings
        return {}, warnings
