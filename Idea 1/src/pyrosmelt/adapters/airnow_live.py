"""Recent US hourly SO2 from the EPA AirNow API. Needs AIRNOW_API_KEY; degrades cleanly without it."""
from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone

import httpx

from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import So2Hour

logger = logging.getLogger(__name__)
URL = "https://www.airnowapi.org/aq/data/"
ATTRIBUTION = "US EPA AirNow API (preliminary data)"
BOX_DEG = 0.15


class AirNowLiveAdapter:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def fetch(
        self, site_id: str, lat: float, lon: float, start: date, end: date
    ) -> tuple[list[So2Hour], bool, list[str]]:
        """Returns (hours, is_valid, warnings)."""
        key = os.getenv("AIRNOW_API_KEY")
        if not key:
            warning = "AIRNOW_API_KEY unset: no live SO2"
            logger.warning("%s: %s", site_id, warning)
            return [], False, [warning]
        query = {
            "startDate": f"{start}T00", "endDate": f"{end}T23", "parameters": "SO2",
            "BBOX": f"{lon - BOX_DEG:.3f},{lat - BOX_DEG:.3f},{lon + BOX_DEG:.3f},{lat + BOX_DEG:.3f}",
            "dataType": "C", "format": "application/json", "verbose": "1", "API_KEY": key,
        }
        try:
            rows = (await request(self.client, "GET", URL, params=query)).json()
            hours = [self._row(site_id, r) for r in rows if float(r["Value"]) > -900]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            warning = f"airnow_request_failed: {describe_error(exc)}"
            logger.warning("%s: %s", site_id, warning)
            return [], False, [warning]
        return hours, bool(hours), [] if hours else ["airnow_no_so2_monitor_reporting_nearby"]

    @staticmethod
    def _row(site_id: str, r: dict) -> So2Hour:
        event = datetime.strptime(r["UTC"], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
        return So2Hour(
            site_id=site_id, station_id=str(r["FullAQSCode"]), event_time_utc=event,
            knowledge_time_utc=event + timedelta(hours=1), source_attribution=ATTRIBUTION,
            value=float(r["Value"]), unit=str(r["Unit"]).lower(),
        )
