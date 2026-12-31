"""European hourly SO2 from the EEA download service: verified (E1a) and up-to-date (UTD) files."""
from __future__ import annotations

import io
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd

from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import So2Hour

logger = logging.getLogger(__name__)
API = "https://eeadmz1-downloads-api-appservice.azurewebsites.net/ParquetFile/urls"
ATTRIBUTION = "European Environment Agency air quality download service"
DATASETS = {"utd": 1, "e1a": 2}  # up-to-date first, then verified, which wins on overlap


class EeaSo2Adapter:
    def __init__(self, client: httpx.AsyncClient, cache_dir: Path, utc_offset_hours: float, utd_latency_hours: float):
        self.client, self.cache_dir = client, cache_dir
        self.utc_offset = timedelta(hours=utc_offset_hours)
        self.utd_latency = timedelta(hours=utd_latency_hours)

    async def _file_url(self, dataset: str, country: str, point: str, start: date, end: date) -> str | None:
        body = {
            "countries": [country], "cities": [], "pollutants": ["SO2"], "dataset": DATASETS[dataset],
            "dateTimeStart": f"{start}T00:00:00Z", "dateTimeEnd": f"{end}T23:59:59Z", "aggregationType": "hour",
        }
        listing = (await request(self.client, "POST", API, json=body)).text
        return next((u for u in listing.split() if u.endswith(f"/{point}.parquet")), None)

    def parse(self, content: bytes, site_id: str, point: str, dataset: str, start: date, end: date) -> list[So2Hour]:
        table = pd.read_parquet(io.BytesIO(content), columns=["Start", "Value", "Unit", "Validity", "ResultTime"])
        event = (table.Start - self.utc_offset).dt.tz_localize("UTC")
        keep = (event.dt.date >= start) & (event.dt.date <= end) & (table.Validity > 0)
        archival = dataset == "e1a"
        out = []
        for when, value, unit, reported in zip(
            event[keep], table.Value[keep].astype(float), table.Unit[keep], table.ResultTime[keep]
        ):
            when = when.to_pydatetime()
            known = when + timedelta(hours=1) + self.utd_latency
            if archival:
                known = max(known, reported.to_pydatetime().replace(tzinfo=timezone.utc))
            out.append(
                So2Hour(
                    site_id=site_id, station_id=point, event_time_utc=when, knowledge_time_utc=known,
                    source_attribution=f"{ATTRIBUTION} ({dataset.upper()})", value=value,
                    unit="ug/m3", is_archival_lagged=archival,
                )
            )
        return out

    async def fetch(
        self, site_id: str, country: str, point: str, start: date, end: date
    ) -> tuple[list[So2Hour], list[str]]:
        merged: dict[datetime, So2Hour] = {}
        warnings: list[str] = []
        for dataset in DATASETS:
            try:
                url = await self._file_url(dataset, country, point, start, end)
                if url is None:
                    warnings.append(f"eea_{dataset}_no_file_for_{point}")
                    continue
                cache = self.cache_dir / f"eea_{dataset}_{point}_{start}_{end}.parquet"
                if cache.exists():
                    content = cache.read_bytes()
                else:
                    content = (await request(self.client, "GET", url)).content
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    cache.write_bytes(content)
                for hour in self.parse(content, site_id, point, dataset, start, end):
                    merged[hour.event_time_utc] = hour
            except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
                warnings.append(f"eea_{dataset}_failed: {describe_error(exc)}")
        for w in warnings:
            logger.warning("%s: %s", site_id, w)
        return [merged[k] for k in sorted(merged)], warnings
