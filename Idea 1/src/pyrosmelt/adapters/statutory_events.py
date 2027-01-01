"""Official shutdown notices: WARN Act filings and excess-emission (breakdown) reports.

Two jobs, kept apart:
  fetch_notices  reads the live registers listed in config/a1_statutory_events.yaml and says which plants they mention.
  anchors        turns the reviewed events in that file into dated readings for the filter. Only events marked
                 anchor: true count. A live notice never moves an estimate by itself, because notices seldom name a furnace.
"""
from __future__ import annotations

import html
import io
import logging
import re
from collections.abc import Iterable
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from orbital_core.models import SensorObservationBase
from pyrosmelt.adapters._http import describe_error, request
from pyrosmelt.engine import StatutoryAnchor

logger = logging.getLogger(__name__)
US_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
LONG_DATE = re.compile(r"\b([A-Z][a-z]+ \d{1,2}, \d{4})\b")
EASTERN = ZoneInfo("America/New_York")


class StatutoryNotice(SensorObservationBase):
    """One row of a live register. site_id is the atlas plant, or UNMATCHED."""

    source_id: str
    notice_type: str
    state: str
    company: str
    place: str
    effective_date: date | None = None
    jobs_affected: int | None = None
    details: str = ""


class SourceStatus(BaseModel):
    source_id: str
    notice_type: str
    state: str
    status: str  # OK or BLOCKED
    detail: str
    notices_read: int = 0
    notices_matched: int = 0


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _date(text: str) -> date | None:
    """First date in the text, written 7/15/2025 or July 15, 2025."""
    short, long = US_DATE.search(text), LONG_DATE.search(text)
    try:
        if short:
            month, day, year = map(int, short.groups())
            return date(year, month, day)
        return datetime.strptime(long.group(1), "%B %d, %Y").date() if long else None
    except ValueError:
        return None


def _number(text: str) -> int | None:
    digits = re.search(r"\d[\d,]*", text)
    return int(digits.group().replace(",", "")) if digits else None


def _utc(day: date, end: bool = False) -> datetime:
    return datetime.combine(day, time(23, 59, 59) if end else time(0), tzinfo=timezone.utc)


class StatutoryEventsAdapter:
    def __init__(self, client: httpx.AsyncClient, config: dict[str, Any]):
        self.client, self.config = client, config

    def _plant(self, company: str, place: str) -> str:
        for m in self.config["plant_matches"]:
            if re.search(m["company"], company, re.I) and re.search(m["place"], place, re.I):
                return m["plant_id"]
        return "UNMATCHED"

    def _notice(self, source: dict, company: str, place: str, filed: datetime, **extra: Any) -> StatutoryNotice:
        return StatutoryNotice(
            site_id=source.get("plant_id") or self._plant(company, place), event_time_utc=filed, knowledge_time_utc=filed,
            source_attribution=source["attribution"], source_id=source["source_id"], notice_type=source["type"],
            state=source["state"], company=company, place=place, **extra,
        )

    # ---- one reader per register format ----
    def read_michigan_json(self, response: httpx.Response, source: dict) -> list[StatutoryNotice]:
        out = []
        for row in response.json()["Results"]:
            posted = re.search(r"/SearchData/(\d{4})/(\d\d)/(\d\d)/", row["Path"])
            title = re.search(r"<h3>(.*?)</h3>|class=\"content-title-link\"[^>]*>(.*?)</a>\s*</div>\s*<div><p", row["Html"], re.S)
            company = _text(next((g for g in title.groups() if g), "")) if title else ""
            body = _text(row["Html"])
            field = lambda name: (re.search(rf"{name}:\s*(.*?)(?= [A-Z][a-z]+(?: [a-z]+)*:|$)", body) or [None, ""])[1]
            if posted:
                out.append(self._notice(
                    source, company or row["Path"].rsplit("/", 1)[-1].replace("-", " "), field("City") or field("Site address") or body[:200],
                    _utc(date(*map(int, posted.groups()))), effective_date=_date(field("Layoff date")),
                    jobs_affected=_number(field("Number of jobs impacted")), details=field("Type of company action"),
                ))
        return out

    def read_indiana_table(self, response: httpx.Response, source: dict) -> list[StatutoryNotice]:
        out = []
        for row in re.findall(r"<tr.*?</tr>", response.text, re.S):
            cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            filed = _date(cells[3]) if len(cells) >= 8 else None
            if filed:  # rows without a date only point to revised letters
                out.append(self._notice(
                    source, cells[0], cells[1], _utc(filed), effective_date=_date(cells[4]), jobs_affected=_number(cells[2]),
                    details={"LO": "Layoff", "CL": "Closure"}.get(cells[7], cells[7]),
                ))
        return out

    def read_achd_breakdown_pdf(self, response: httpx.Response, source: dict) -> list[StatutoryNotice]:
        """The form is page 1. Names and phone numbers of the people on it are not kept."""
        text = PdfReader(io.BytesIO(response.content)).pages[0].extract_text(extraction_mode="layout")
        when = re.search(r"Date and time of Breakdown\s*:\s*(\d\d/\d\d/\d{4})\s+(\d\d:\d\d:\d\d [AP]M)", text)
        what = re.search(r"Nature of Breakdown\s*:\s*(.+)", text)
        company = re.search(r"Company Name\s*:\s*(.+)", text)
        if not (when and what and company):
            raise ValueError("breakdown form layout not recognised")
        local = datetime.strptime(" ".join(when.groups()), "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=EASTERN)
        return [self._notice(source, company.group(1).strip(), "Allegheny County", local.astimezone(timezone.utc),
                             effective_date=local.date(), details=what.group(1).strip())]

    def read_reachability(self, response: httpx.Response, source: dict) -> list[StatutoryNotice]:
        raise ValueError("site answers now: write a reader for its excess-emission list")

    # ---- live registers ----
    async def fetch_notices(self) -> tuple[list[StatutoryNotice], list[SourceStatus]]:
        """Never raises: a register that refuses or changes its layout is reported as BLOCKED."""
        notices: list[StatutoryNotice] = []
        statuses = []
        for source in self.config["sources"]:
            base = dict(source_id=source["source_id"], notice_type=source["type"], state=source["state"])
            try:
                response = await request(self.client, "GET", source["url"])
                found = getattr(self, f"read_{source['reader']}")(response, source)
            except (httpx.HTTPError, PyPdfError, ValueError, KeyError) as exc:
                statuses.append(SourceStatus(**base, status="BLOCKED", detail=describe_error(exc)))
                logger.warning("%s BLOCKED: %s", source["source_id"], describe_error(exc))
                continue
            matched = sum(n.site_id != "UNMATCHED" for n in found)
            span = f"{min(n.event_time_utc for n in found).date()} to {max(n.event_time_utc for n in found).date()}" if found else "no rows"
            statuses.append(SourceStatus(**base, status="OK", detail=span, notices_read=len(found), notices_matched=matched))
            notices += found
        return notices, statuses

    # ---- reviewed events ----
    def anchors(self, unit_id: str, start: date, end: date) -> list[StatutoryAnchor]:
        return [
            StatutoryAnchor(
                site_id=unit_id, event_id=e["event_id"], reading=e["reading"], event_time_utc=_utc(e["effective_date"]),
                knowledge_time_utc=max(_utc(e["effective_date"]), _utc(e["knowledge_date"], end=True)),
                source_attribution=f"{e['type']} {e['event_id']}: {e['source']}",
            )
            for e in self._active_events()
            if unit_id in e["unit_ids"] and start <= e["effective_date"] <= end
        ]

    def _active_events(self) -> Iterable[dict[str, Any]]:
        return (e for e in self.config["events"] if e["anchor"])
