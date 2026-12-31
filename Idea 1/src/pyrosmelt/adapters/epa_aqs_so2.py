"""Historical US hourly SO2: EPA AirData hourly_42401_{YEAR}.zip (no key, lags by months)."""
from __future__ import annotations

import io
import logging
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd

from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import So2Hour

logger = logging.getLogger(__name__)
URL = "https://aqs.epa.gov/aqsweb/airdata/hourly_42401_{year}.zip"
ATTRIBUTION = "US EPA Air Quality System (AirData hourly 42401 SO2)"
MAX_CACHE_BYTES = 2_000_000
COLUMNS = [
    "State Code", "County Code", "Site Num", "POC", "Date GMT", "Time GMT",
    "Sample Measurement", "Units of Measure", "Date of Last Change",
]


class EpaAqsSo2Adapter:
    is_archival_lagged = True

    def __init__(self, client: httpx.AsyncClient, cache_dir: Path, target_fips: list[str]):
        self.client, self.cache_dir, self.target_fips = client, cache_dir, sorted(target_fips)

    def filter_archive(self, zipped: bytes) -> pd.DataFrame:
        """Keep only the target counties, reading the big CSV in chunks."""
        keep = []
        with zipfile.ZipFile(io.BytesIO(zipped)) as archive:
            with archive.open(archive.namelist()[0]) as handle:
                codes = {"State Code": str, "County Code": str, "Site Num": str}
                for chunk in pd.read_csv(handle, usecols=COLUMNS, dtype=codes, chunksize=500_000):
                    fips = chunk["State Code"].str.zfill(2) + "-" + chunk["County Code"].str.zfill(3)
                    keep.append(chunk[fips.isin(self.target_fips)].assign(fips=fips))
        table = pd.concat(keep, ignore_index=True)
        return pd.DataFrame(
            {
                "station_id": table["fips"] + "-" + table["Site Num"].str.zfill(4),
                "event_time_utc": pd.to_datetime(table["Date GMT"] + " " + table["Time GMT"], utc=True),
                "value": table["Sample Measurement"].astype("float32"),
                "unit": "ppb",
                "last_change": pd.to_datetime(table["Date of Last Change"], utc=True),
            }
        )

    async def load_year(self, year: int) -> pd.DataFrame:
        path = self.cache_dir / f"epa_aqs_so2_{year}.parquet"
        if path.exists():
            return pd.read_parquet(path)
        response = await request(self.client, "GET", URL.format(year=year))
        table = self.filter_archive(response.content)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        table.to_parquet(path, index=False, compression="zstd")
        if path.stat().st_size > MAX_CACHE_BYTES:
            logger.warning("%s is %d bytes, above the 2 MB target", path.name, path.stat().st_size)
        return table

    async def fetch(self, site_id: str, station_id: str, start: date, end: date) -> tuple[list[So2Hour], list[str]]:
        warnings: list[str] = []
        frames = []
        for year in range(start.year, end.year + 1):
            try:
                frames.append(await self.load_year(year))
            except (httpx.HTTPError, zipfile.BadZipFile, ValueError, KeyError) as exc:
                warnings.append(f"epa_aqs_{year}_unavailable: {describe_error(exc)}")
        if not frames:
            return [], warnings
        table = pd.concat(frames, ignore_index=True)
        table = table[table.station_id == station_id]
        days = table.event_time_utc.dt.date
        window = table[(days >= start) & (days <= end)]
        window = window.groupby("event_time_utc", as_index=False).agg(
            value=("value", "mean"), unit=("unit", "first"), last_change=("last_change", "max")
        )
        if window.empty:
            newest = days.max() if len(days) else None
            warnings.append(f"epa_aqs_no_hours_in_window: {station_id} archive ends {newest}")
        out = []
        for r in window.itertuples():
            event = r.event_time_utc.to_pydatetime()
            known = max(r.last_change.to_pydatetime(), event + timedelta(hours=1))
            out.append(
                So2Hour(
                    site_id=site_id, station_id=station_id, event_time_utc=event, knowledge_time_utc=known,
                    source_attribution=ATTRIBUTION, value=float(r.value), unit=r.unit, is_archival_lagged=True,
                )
            )
        for w in warnings:
            logger.warning("%s: %s", site_id, w)
        return out, warnings
