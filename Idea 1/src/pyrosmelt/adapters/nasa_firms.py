"""NASA FIRMS VIIRS 375 m night-time fire power.

With NASA_FIRMS_MAP_KEY: any date range. Without it: NASA's public 7-day files only,
so older days are reported as unobserved instead of failing.
"""
from __future__ import annotations

import io
import logging
import os
from datetime import date, datetime, timedelta, timezone

import httpx
import pandas as pd

from orbital_core.geometry import compute_distance_km
from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import ViirsNightDetection

logger = logging.getLogger(__name__)
BASE = "https://firms.modaps.eosdis.nasa.gov"
ATTRIBUTION = "NASA FIRMS VIIRS 375 m active fire (NASA EOSDIS LANCE)"
KEYLESS_FILES = {
    "N20": "noaa-20-viirs-c2/csv/J1_VIIRS_C2_{region}_7d.csv",
    "N21": "noaa-21-viirs-c2/csv/J2_VIIRS_C2_{region}_7d.csv",
    "SNPP": "suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_{region}_7d.csv",
}
KEYED_SOURCES = ("VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "VIIRS_SNPP_NRT")
KEYED_DAYS_PER_CALL = 5
KEYLESS_DAYS = 7
LATENCY = timedelta(hours=3)


class NasaFirmsAdapter:
    def __init__(self, client: httpx.AsyncClient, radius_km: float):
        self.client, self.radius_km = client, radius_km

    def parse(self, text: str, site_id: str, lat: float, lon: float, start: date, end: date) -> list[ViirsNightDetection]:
        table = pd.read_csv(io.StringIO(text), dtype={"acq_time": str})
        if table.empty or "frp" not in table.columns:
            return []
        near = table[(table.latitude.sub(lat).abs() < 0.1) & (table.longitude.sub(lon).abs() < 0.2)]
        out = []
        for r in near[near.daynight == "N"].itertuples():
            event = datetime.strptime(f"{r.acq_date} {str(r.acq_time).zfill(4)}", "%Y-%m-%d %H%M")
            event = event.replace(tzinfo=timezone.utc)
            distance = compute_distance_km(lon, lat, r.longitude, r.latitude)
            if start <= event.date() <= end and distance <= self.radius_km:
                out.append(
                    ViirsNightDetection(
                        site_id=site_id, event_time_utc=event, knowledge_time_utc=event + LATENCY,
                        source_attribution=ATTRIBUTION, frp_mw=float(r.frp), distance_km=distance,
                        satellite=str(r.satellite),
                    )
                )
        return out

    async def fetch(
        self, site_id: str, lat: float, lon: float, start: date, end: date, region: str | None, today: date
    ) -> tuple[list[ViirsNightDetection], list[str]]:
        key = os.getenv("NASA_FIRMS_MAP_KEY")
        urls: list[str] = []
        warnings: list[str] = []
        if key:
            box = f"{lon - 0.1:.3f},{lat - 0.1:.3f},{lon + 0.1:.3f},{lat + 0.1:.3f}"
            day = start
            while day <= end:
                span = min(KEYED_DAYS_PER_CALL, (end - day).days + 1)
                urls += [f"{BASE}/api/area/csv/{key}/{s}/{box}/{span}/{day}" for s in KEYED_SOURCES]
                day += timedelta(days=span)
        else:
            first = today - timedelta(days=KEYLESS_DAYS)
            warnings.append(f"NASA_FIRMS_MAP_KEY unset: VIIRS only covers {first} onward")
            if region and end >= first:
                urls = [f"{BASE}/data/active_fire/{f.format(region=region)}" for f in KEYLESS_FILES.values()]
        found: list[ViirsNightDetection] = []
        for url in urls:
            try:
                text = (await request(self.client, "GET", url)).text
                found += self.parse(text, site_id, lat, lon, start, end)
            except (httpx.HTTPError, ValueError) as exc:
                warnings.append(f"firms_request_failed: {describe_error(exc)}")
        for w in warnings:
            logger.warning("%s: %s", site_id, w)
        return sorted(found, key=lambda d: d.event_time_utc), warnings
