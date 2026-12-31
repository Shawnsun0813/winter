"""P1: NOAA airport weather (rain and freeze days) and NOAA storm reports (large hail near a roof)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import httpx
from pydantic import BaseModel

from reit_sno.adapters.http import PoliteClient
from reit_sno.models import HailCheck, WeatherDelay
from reit_sno.spatial import distance_m

logger = logging.getLogger(__name__)


class WeatherConfig(BaseModel):
    window_days: int
    heavy_rain_mm: float
    freeze_tmax_c: float
    station_search_deg: float
    min_coverage: float
    station_list_url: str
    daily_url: str


class HailConfig(BaseModel):
    min_size_in: float
    radius_km: float
    annual_url: str
    daily_url: str


class Station(NamedTuple):
    id: str
    name: str
    km: float


class HailReport(NamedTuple):
    day: date
    size_in: float
    lat: float
    lon: float


Days = dict[date, dict[str, float]]


class NceiDailyAdapter:
    """NOAA NCEI daily summaries from airport (ASOS, id USW...) stations. No key needed."""

    def __init__(self, http: PoliteClient, config: WeatherConfig, cache_dir: Path) -> None:
        self._http = http
        self._config = config
        self._list_path = cache_dir / "noaa_airport_stations.txt"

    async def stations_near(self, lat: float, lon: float) -> list[Station]:
        if not self._list_path.exists():
            text = (await self._http.get(self._config.station_list_url)).text
            airports = [line for line in text.splitlines() if line.startswith("USW")]
            if not airports:
                raise RuntimeError("the NOAA station list holds no airport stations")
            self._list_path.parent.mkdir(exist_ok=True)
            self._list_path.write_text("\n".join(airports), encoding="utf-8")
        reach, near = self._config.station_search_deg, []
        for line in self._list_path.read_text(encoding="utf-8").splitlines():  # fixed-width columns
            y, x = float(line[12:20]), float(line[21:30])
            if abs(y - lat) <= reach and abs(x - lon) <= reach:
                near.append(Station(line[:11], line[41:71].strip(), round(distance_m(lon, lat, x, y) / 1000, 1)))
        return sorted(near, key=lambda s: (s.km, s.id))

    async def nearest_complete(self, lat: float, lon: float, start: date, end: date, need: set[str]) -> tuple[Station, Days] | None:
        """The nearest airport that reports every needed value on enough days."""
        stations = await self.stations_near(lat, lon)
        if not stations:
            return None
        rows = (await self._http.get(self._config.daily_url, {
            "dataset": "daily-summaries", "stations": ",".join(s.id for s in stations), "startDate": str(start),
            "endDate": str(end), "dataTypes": "PRCP,TMAX,TMIN", "units": "metric", "format": "json",
        })).json()
        days: dict[str, Days] = {}
        for r in rows:
            values = {k: float(r[k]) for k in ("PRCP", "TMAX", "TMIN") if r.get(k, "").strip()}
            if need <= values.keys():
                days.setdefault(r["STATION"], {})[date.fromisoformat(r["DATE"])] = values
        for station in stations:
            found = days.get(station.id, {})
            if len(found) / (end - start).days >= self._config.min_coverage:
                return station, found
            if found:
                logger.warning("weather station %s reports only %d days, trying the next one", station.name, len(found))
        return None

    async def delay_days(self, lat: float, lon: float, today: date) -> WeatherDelay | None:
        config = self._config
        start = today - timedelta(days=config.window_days)
        if (best := await self.nearest_complete(lat, lon, start, today, {"PRCP", "TMAX"})) is None:
            return None
        station, days = best
        rain = {d for d, v in days.items() if v["PRCP"] >= config.heavy_rain_mm}
        freeze = {d for d, v in days.items() if v["TMAX"] < config.freeze_tmax_c}
        return WeatherDelay(
            station_id=station.id, station_name=station.name, station_km=station.km, window_start=start,
            window_end=max(days), days_observed=len(days), heavy_rain_days=len(rain), freeze_days=len(freeze),
            disruption_days=len(rain | freeze),
        )

    async def minimum_temperatures(self, lat: float, lon: float, start: date, end: date) -> dict[date, float]:
        best = await self.nearest_complete(lat, lon, start, end, {"TMIN"})
        return {day: values["TMIN"] for day, values in best[1].items()} if best else {}


class SpcHailAdapter:
    """NOAA Storm Prediction Center hail reports: final yearly files, and daily files for the open year."""

    def __init__(self, http: PoliteClient, config: HailConfig, cache_dir: Path) -> None:
        self._http = http
        self._config = config
        self._cache_dir = cache_dir

    async def reports(self, start: date, today: date) -> list[HailReport]:
        years = await asyncio.gather(*(self._year(y, today) for y in range(start.year, today.year + 1)))
        return [r for year in years for r in year if start <= r.day <= today]

    async def _year(self, year: int, today: date) -> list[HailReport]:
        path = self._cache_dir / f"spc_hail_{year}.csv"
        if path.exists():
            return self._parse_annual(path.read_text(encoding="utf-8"))
        try:
            text = (await self._http.get(self._config.annual_url.format(year=year))).text
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            return await self._open_year(year, today)
        self._cache_dir.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        return self._parse_annual(text)

    @staticmethod
    def _parse_annual(text: str) -> list[HailReport]:
        rows = csv.DictReader(io.StringIO(text))
        return [HailReport(date.fromisoformat(r["date"]), float(r["mag"]), float(r["slat"]), float(r["slon"])) for r in rows]

    async def _open_year(self, year: int, today: date) -> list[HailReport]:
        """No yearly file yet: one small file per finished day. Finished days are cached and not asked for again."""
        path = self._cache_dir / f"spc_hail_{year}_daily.json"
        days: dict[str, list[list[float]]] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        first, last = date(year, 1, 1), min(date(year, 12, 31), today - timedelta(days=1))
        missing = [d for n in range((last - first).days + 1) if str(d := first + timedelta(days=n)) not in days]

        async def fetch(day: date) -> tuple[date, list[list[float]] | None]:
            try:
                return day, self._parse_daily((await self._http.get(self._config.daily_url.format(day=day))).text)
            except (httpx.HTTPStatusError, RuntimeError) as exc:
                logger.warning("no hail file for %s: %r", day, exc)
                return day, None

        for day, rows in await asyncio.gather(*(fetch(d) for d in missing)):
            if rows is not None:
                days[str(day)] = rows
        self._cache_dir.mkdir(exist_ok=True)
        path.write_text(json.dumps(days), encoding="utf-8")
        if gaps := (last - first).days + 1 - len(days):
            logger.warning("%d days of %d have no hail file", gaps, year)
        return [HailReport(date.fromisoformat(d), *row) for d, rows in days.items() for row in rows]

    @staticmethod
    def _parse_daily(text: str) -> list[list[float]]:
        """Daily files give the size in hundredths of an inch."""
        rows = []
        for r in csv.DictReader(io.StringIO(text)):
            try:
                rows.append([float(r["Size"]) / 100, float(r["Lat"]), float(r["Lon"])])
            except (TypeError, ValueError):
                logger.warning("hail report without a size or position skipped: %s", dict(r))
        return rows

    def check(self, lat: float, lon: float, reports: list[HailReport]) -> HailCheck:
        large = [r for r in reports if r.size_in >= self._config.min_size_in and abs(r.lat - lat) < 1 and abs(r.lon - lon) < 1.5]
        near = sorted((distance_m(lon, lat, r.lon, r.lat) / 1000, r) for r in large)
        hits = [r for km, r in near if km <= self._config.radius_km]
        return HailCheck(
            hit=bool(hits), hit_dates=sorted({r.day for r in hits}), max_size_in=max((r.size_in for r in hits), default=None),
            nearest_large_hail_km=round(near[0][0], 1) if near else None,
        )
