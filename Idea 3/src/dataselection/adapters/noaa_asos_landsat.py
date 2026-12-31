"""Layer 4 weather: 10 years of hourly airport ASOS, with Open-Meteo as fallback.

Landsat LST urban-heat-island extraction is P1; P0 uses the YAML dT_UHI prior.
"""

from __future__ import annotations

import io
import logging
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from dataselection.adapters.http import SourceError, request, request_json

logger = logging.getLogger(__name__)
COLUMNS = ["t_db_c", "rh_pct", "wind_from_deg", "wind_speed"]


class AsosAdapter:
    source = "NOAA/FAA ASOS hourly METAR via Iowa Environmental Mesonet"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], cache_dir: Path | None):
        self.client, self.cfg, self.cache_dir = client, cfg, cache_dir

    async def hourly(self, station: str, end: date) -> pd.DataFrame:
        start = end.replace(year=end.year - self.cfg["years"])
        path = self.cache_dir / f"asos_{station}_{start:%Y%m%d}_{end:%Y%m%d}.csv" if self.cache_dir else None
        if path and path.exists():
            text = path.read_text(encoding="utf-8")
        else:
            params = [("station", station), *(("data", v) for v in ("tmpc", "relh", "drct", "sknt")),
                      ("year1", start.year), ("month1", start.month), ("day1", start.day),
                      ("year2", end.year), ("month2", end.month), ("day2", end.day),
                      ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"), ("missing", "M"), ("trace", "T"), ("report_type", "3")]
            text = (await request(self.client, "GET", self.cfg["url"], params=params, timeout=300.0)).text
            if path:
                path.write_text(text, encoding="utf-8")
        df = pd.read_csv(io.StringIO(text), na_values="M")
        if not {"tmpc", "relh", "drct", "sknt"} <= set(df.columns) or df.empty:
            raise SourceError(f"ASOS {station}: unexpected or empty response")
        return df.rename(columns={"tmpc": "t_db_c", "relh": "rh_pct", "drct": "wind_from_deg", "sknt": "wind_speed"})[COLUMNS]


class OpenMeteoAdapter:
    source = "Open-Meteo historical archive (CC BY 4.0)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], years: int = 10):
        self.client, self.url, self.years = client, cfg["url"], years

    async def hourly(self, lat: float, lon: float, end: date) -> pd.DataFrame:
        data = await request_json(self.client, "GET", self.url, params={
            "latitude": lat, "longitude": lon, "start_date": end.replace(year=end.year - self.years).isoformat(),
            "end_date": end.isoformat(), "hourly": "temperature_2m,relative_humidity_2m,wind_direction_10m,wind_speed_10m",
        })
        h = data["hourly"]
        return pd.DataFrame(dict(zip(COLUMNS, (h["temperature_2m"], h["relative_humidity_2m"], h["wind_direction_10m"], h["wind_speed_10m"]), strict=True)), dtype=float)


async def station_weather(
    asos: AsosAdapter, fallback: OpenMeteoAdapter, station: str, lat: float, lon: float, end: date
) -> tuple[pd.DataFrame, str]:
    try:
        return await asos.hourly(station, end), AsosAdapter.source
    except SourceError as e:
        logger.warning("ASOS %s failed (%s); using Open-Meteo", station, e)
        return await fallback.hourly(lat, lon, end), OpenMeteoAdapter.source
