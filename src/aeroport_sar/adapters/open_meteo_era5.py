"""Hourly rain, snow and temperature from Open-Meteo ERA5, used only to drop wet or snowy radar passes."""
from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path

import httpx
import pandas as pd

from aeroport_sar.engine import WeatherHour
from orbital_core.http_client import describe_error, request

logger = logging.getLogger(__name__)
URL = "https://archive-api.open-meteo.com/v1/archive"
ATTRIBUTION = "Open-Meteo.com ERA5 reanalysis (CC BY 4.0)"
FIELDS = {"precipitation": "precip_mm", "snowfall": "snowfall_cm", "snow_depth": "snow_depth_m", "temperature_2m": "temp_c"}


class OpenMeteoEra5Adapter:
    def __init__(self, client: httpx.AsyncClient, cache_dir: Path | None = None):
        self.client, self.cache_dir = client, cache_dir

    async def fetch(self, site_id: str, lat: float, lon: float, start: date, end: date) -> tuple[dict[datetime, WeatherHour], list[str]]:
        cache = self.cache_dir / f"weather_{site_id}_{start}_{end}.parquet" if self.cache_dir else None
        if cache and cache.exists():
            table = pd.read_parquet(cache)
        else:
            query = {"latitude": lat, "longitude": lon, "start_date": str(start), "end_date": str(end),
                     "hourly": ",".join(FIELDS), "timezone": "GMT"}
            try:
                hourly = (await request(self.client, "GET", URL, params=query, backoff_s=20.0)).json()["hourly"]
                table = pd.DataFrame({"hour": pd.to_datetime(hourly["time"], utc=True), **{v: hourly[k] for k, v in FIELDS.items()}}).dropna()
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                logger.warning("%s: weather failed: %s", site_id, describe_error(exc))
                return {}, [f"weather_failed: {describe_error(exc)}"]
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                table.to_parquet(cache, index=False)
        columns = list(FIELDS.values())
        values = table[columns].astype(float).to_dict("records")
        return {h.to_pydatetime(): WeatherHour(**v) for h, v in zip(table.hour, values)}, []
