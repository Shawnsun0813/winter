"""NASA FIRMS VIIRS 375 m night-time fire power.

Finished years come from NASA's yearly country files, which need no key. NASA publishes those some time after the year ends.
Until then, and for this year, the keyed area API is used, or without NASA_FIRMS_MAP_KEY the public 7-day files; the older
days of this year are then reported as unobserved.
The API splits its archive: "SP" is the final version of older days, "NRT" the quick version of the last months.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
from calendar import monthrange
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from orbital_core.geometry import compute_distance_km
from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import ViirsNightDetection

logger = logging.getLogger(__name__)
BASE = "https://firms.modaps.eosdis.nasa.gov"
ATTRIBUTION = "NASA FIRMS VIIRS 375 m active fire (NASA EOSDIS LANCE)"
KEYLESS_FILES = (
    "noaa-20-viirs-c2/csv/J1_VIIRS_C2_{region}_7d.csv",
    "noaa-21-viirs-c2/csv/J2_VIIRS_C2_{region}_7d.csv",
    "suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_{region}_7d.csv",
)
YEARLY_FILES = ("viirs-snpp", "viirs-jpss1")
KEYED_SOURCES = tuple(f"VIIRS_{s}_{v}" for s in ("NOAA20", "NOAA21", "SNPP") for v in ("SP", "NRT"))
KEYED_DAYS_PER_CALL = 5
KEYLESS_DAYS = 7
SETTLED_AFTER = timedelta(days=10)  # a finished month is kept on disk once late data has had time to arrive
LATENCY = timedelta(hours=3)
COLUMNS = ["latitude", "longitude", "acq_date", "acq_time", "satellite", "frp"]
Part = tuple[pd.DataFrame, list[str]]


def read_nights(text: str) -> pd.DataFrame:
    """Night rows only. Raises ValueError when NASA answers with a message instead of a table."""
    table = pd.read_csv(io.StringIO(text), dtype={"acq_time": str, "satellite": str})
    if "frp" not in table.columns:
        raise ValueError("reply is not a fire table")
    return table.loc[table.daynight == "N", COLUMNS]


class NasaFirmsAdapter:
    def __init__(self, client: httpx.AsyncClient, radius_km: float, cache: Path, areas: dict[str, Any], today: date):
        self.client, self.radius_km, self.cache, self.areas, self.today = client, radius_km, cache, areas, today
        self._parts: dict[str, asyncio.Task[Part]] = {}  # plants of one region share their downloads
        self._gate = asyncio.Semaphore(3)  # keeps memory low and the server happy

    async def _table(self, url: str) -> pd.DataFrame:
        async with self._gate:
            return read_nights((await request(self.client, "GET", url)).text)

    async def _collect(self, urls: list[str], keep_as: Path | None) -> Part:
        """All tables behind the urls. Kept on disk only when nothing failed."""
        if keep_as is not None and keep_as.exists():
            return pd.read_parquet(keep_as), []
        tables, warnings = [pd.DataFrame(columns=COLUMNS)], []
        for got in await asyncio.gather(*(self._table(u) for u in urls), return_exceptions=True):
            if isinstance(got, (httpx.HTTPError, ValueError)):
                warnings.append(f"firms_request_failed: {describe_error(got)}")
            elif isinstance(got, BaseException):
                raise got
            elif len(got):
                tables.append(got)
        table = pd.concat(tables[1:] or tables).drop_duplicates(COLUMNS[:5], ignore_index=True)
        if keep_as is not None and not warnings:
            keep_as.parent.mkdir(parents=True, exist_ok=True)
            table.to_parquet(keep_as, index=False)
        return table, sorted(set(warnings))

    async def _once(self, name: str, load: Callable[[], Awaitable[Part]]) -> Part:
        if name not in self._parts:
            self._parts[name] = asyncio.ensure_future(load())
        return await self._parts[name]

    async def _year(self, region: str, year: int, key: str | None) -> Part:
        country = self.areas[region]["country"]
        urls = [f"{BASE}/data/country/{s}/{year}/{s}_{year}_{country}.csv" for s in YEARLY_FILES]
        table, warnings = await self._collect(urls, self.cache / f"firms_{country}_{year}.parquet")
        if not (warnings and key and year == self.today.year - 1):
            return table, warnings
        months = await asyncio.gather(*(self._one_month(region, date(year, m, 1), key) for m in range(1, 13)))
        return pd.concat([t for t, _ in months], ignore_index=True), sorted({w for _, problems in months for w in problems})

    async def _one_month(self, region: str, first: date, key: str) -> Part:
        return await self._once(f"{region} {first}", lambda: self._month(region, first, key))

    async def _coverage(self, key: str) -> Part:
        """Which days each API source holds. Asking the wrong one returns an empty table, not an error."""
        try:
            table = pd.read_csv(io.StringIO((await request(self.client, "GET", f"{BASE}/api/data_availability/csv/{key}/all")).text))
            return table.set_index("data_id")[["min_date", "max_date"]].map(date.fromisoformat), []
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            detail = describe_error(exc) if isinstance(exc, httpx.HTTPError) else "no list of sources, is the key valid?"
            return pd.DataFrame(), [f"firms_request_failed: {detail}"]

    async def _month(self, region: str, first: date, key: str) -> Part:
        coverage, warnings = await self._once("coverage", lambda: self._coverage(key))
        if warnings:
            return pd.DataFrame(columns=COLUMNS), warnings
        month_end = first.replace(day=monthrange(first.year, first.month)[1])
        box, day, urls = ",".join(str(x) for x in self.areas[region]["box"]), first, []
        while day <= min(month_end, self.today):
            last = min(day + timedelta(days=KEYED_DAYS_PER_CALL - 1), month_end, self.today)
            urls += [f"{BASE}/api/area/csv/{key}/{s}/{box}/{(last - day).days + 1}/{day}" for s in KEYED_SOURCES
                     if s in coverage.index and coverage.min_date[s] <= last and coverage.max_date[s] >= day]
            day = last + timedelta(days=1)
        settled = month_end + SETTLED_AFTER < self.today
        return await self._collect(urls, self.cache / f"firms_{region}_{first:%Y_%m}.parquet" if settled else None)

    async def _last_week(self, region: str) -> Part:
        return await self._collect([f"{BASE}/data/active_fire/{f.format(region=region)}" for f in KEYLESS_FILES], None)

    def near(self, table: pd.DataFrame, site_id: str, lat: float, lon: float, start: date, end: date) -> list[ViirsNightDetection]:
        out = []
        for r in table[(table.latitude.sub(lat).abs() < 0.1) & (table.longitude.sub(lon).abs() < 0.2)].itertuples():
            event = datetime.strptime(f"{r.acq_date} {str(r.acq_time).zfill(4)}", "%Y-%m-%d %H%M").replace(tzinfo=timezone.utc)
            distance = compute_distance_km(lon, lat, r.longitude, r.latitude)
            if start <= event.date() <= end and distance <= self.radius_km:
                out.append(ViirsNightDetection(
                    site_id=site_id, event_time_utc=event, knowledge_time_utc=event + LATENCY, source_attribution=ATTRIBUTION,
                    frp_mw=float(r.frp), distance_km=distance, satellite=str(r.satellite),
                ))
        return out

    async def _tables(self, start: date, end: date, region: str) -> tuple[list[pd.DataFrame], list[str]]:
        key, this_year = os.getenv("NASA_FIRMS_MAP_KEY"), date(self.today.year, 1, 1)
        parts, warnings = [], []
        for year in range(start.year, min(end.year, this_year.year - 1) + 1):
            parts.append(self._once(f"{region} {year}", lambda y=year: self._year(region, y, key)))
        if end >= this_year and key:
            begin = max(start, this_year)
            for month in range(begin.month, min(end, self.today).month + 1):
                parts.append(self._one_month(region, date(this_year.year, month, 1), key))
        elif end >= this_year:
            first = self.today - timedelta(days=KEYLESS_DAYS)
            warnings.append(f"NASA_FIRMS_MAP_KEY unset: this year's VIIRS only covers {first} onward")
            if end >= first:
                parts.append(self._once(f"{region} week", lambda: self._last_week(region)))
        loaded = await asyncio.gather(*parts)
        return [table for table, _ in loaded], list(dict.fromkeys(warnings + [w for _, problems in loaded for w in problems]))

    async def fetch(
        self, site_id: str, lat: float, lon: float, start: date, end: date, region: str
    ) -> tuple[list[ViirsNightDetection], list[str]]:
        tables, warnings = await self._tables(start, end, region)
        for w in warnings:
            logger.warning("%s: %s", site_id, w)
        found = [d for table in tables for d in self.near(table, site_id, lat, lon, start, end)]
        return sorted(found, key=lambda d: d.event_time_utc), warnings

    async def satellites_by_night(self, start: date, end: date, region: str) -> dict[date, int]:
        """How many satellites reported any night fire in the whole region, per day. A day that is missing here had no data."""
        tables, _ = await self._tables(start, end, region)
        seen = pd.concat([pd.DataFrame(columns=COLUMNS), *tables]).groupby("acq_date").satellite.nunique()
        return {d: int(n) for text, n in seen.items() if start <= (d := date.fromisoformat(text)) <= end}
