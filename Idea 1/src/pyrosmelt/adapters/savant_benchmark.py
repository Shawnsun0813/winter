"""Earth-i SAVANT monthly copper-smelting index, used as an outside check on the filter.

SAVANT sells its data; the free monthly articles give one or two numbers a month. Those numbers are kept in
config/a1_savant_reference.yaml. This module loads them, re-reads the articles to confirm each published number,
and compares them with the share of capacity that our own filter calls inactive. Nothing here feeds the filter.
"""
from __future__ import annotations

import asyncio
import html
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

import httpx
import numpy as np
from pydantic import BaseModel, Field, field_validator

from orbital_core.models import DailyUtilization, utc_now
from pyrosmelt.adapters._http import describe_error, request

Basis = Literal["published", "derived"]
State = Literal["ACTIVE", "INACTIVE"]


class _Row(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    published: date
    url: str


class SavantMonth(_Row):
    """Inactive share of capacity. row = Rest of World, without China."""

    global_: float | None = Field(alias="global", ge=0.0, le=1.0)
    global_basis: Basis | None
    row: float | None = Field(ge=0.0, le=1.0)
    row_basis: Basis | None


class SavantPlant(_Row):
    plant_id: str
    savant_state: State
    note: str


class Agreement(BaseModel):
    months: int
    correlation: float | None
    mean_difference: float | None  # ours minus SAVANT


def month_end(month: str) -> datetime:
    year, number = map(int, month.split("-"))
    first_of_next = date(year + number // 12, number % 12 + 1, 1)
    return datetime.combine(first_of_next - timedelta(days=1), time(23, 59, 59), tzinfo=timezone.utc)


def monthly_means(daily: Sequence[DailyUtilization]) -> dict[str, float]:
    by_month: dict[str, list[float]] = defaultdict(list)
    for d in daily:
        by_month[f"{d.day:%Y-%m}"].append(d.z_mean)
    return {m: float(np.mean(v)) for m, v in by_month.items()}


def inactive_share(means: Mapping[str, Mapping[str, float]], capacity: Mapping[str, float]) -> dict[str, float]:
    """Capacity-weighted 1 - activity per month, over plants that have an estimate in every month."""
    months = set.intersection(*(set(m) for m in means.values())) if means else set()
    total = sum(capacity[p] for p in means)
    return {m: sum(capacity[p] * (1.0 - means[p][m]) for p in means) / total for m in sorted(months)}


def agreement(ours: Mapping[str, float], theirs: Mapping[str, float | None]) -> Agreement:
    pairs = [(ours[m], v) for m, v in theirs.items() if v is not None and m in ours]
    if not pairs:
        return Agreement(months=0, correlation=None, mean_difference=None)
    a, b = np.array(pairs).T
    varied = len(pairs) > 2 and a.std() > 0 and b.std() > 0
    return Agreement(months=len(pairs), correlation=float(np.corrcoef(a, b)[0, 1]) if varied else None,
                     mean_difference=float((a - b).mean()))


class SavantBenchmarkAdapter:
    def __init__(self, client: httpx.AsyncClient, reference: dict[str, Any]):
        self.client, self.base = client, reference["url_base"]
        self.attribution = reference["attribution"]
        self.months = [SavantMonth(**m) for m in reference["months"]]
        self.plants = [SavantPlant(**p) for p in reference["named_plants"]]

    async def confirm_published(self) -> dict[str, str]:
        """Month -> CONFIRMED, NOT_FOUND or BLOCKED: is every number marked published still in its article?"""
        gate = asyncio.Semaphore(4)

        async def check(m: SavantMonth) -> tuple[str, str]:
            wanted = [v for v, basis in ((m.global_, m.global_basis), (m.row, m.row_basis)) if basis == "published"]
            if not wanted:
                return m.month, "DERIVED_ONLY"
            async with gate:
                try:
                    page = (await request(self.client, "GET", self.base + m.url + "/")).text
                except httpx.HTTPError as exc:
                    return m.month, f"BLOCKED: {describe_error(exc)}"
            text = html.unescape(re.sub(r"<[^>]+>", " ", page))
            found = all(re.search(rf"(?<![\d.]){re.escape(f'{v * 100:.3g}')}(\.0)?\s?%", text) for v in wanted)
            return m.month, "CONFIRMED" if found else "NOT_FOUND"

        return dict(await asyncio.gather(*(check(m) for m in self.months)))

    def crosscheck_index(self, ours: Mapping[str, float], plants: int, confirmed: Mapping[str, str], source: str) -> list[dict[str, Any]]:
        """One row per SAVANT month. Our own months without a SAVANT number are not listed."""
        rows = []
        for m in self.months:
            mine = ours.get(m.month)
            rows.append({
                "check_type": "monthly_index", "month": m.month, "plant_id": None, "plants_in_engine_index": plants,
                "engine_inactive_share": mine, "savant_row_inactive_share": m.row, "savant_row_basis": m.row_basis,
                "savant_global_inactive_share": m.global_, "savant_global_basis": m.global_basis,
                "difference_to_row": mine - m.row if mine is not None and m.row is not None else None,
                "article_check": confirmed.get(m.month), **self._times(m, source),
            })
        return rows

    def crosscheck_plants(
        self, means: Mapping[str, Mapping[str, float]], passes: Mapping[str, Mapping[str, tuple[int, int]]],
        inactive_below: float, min_clear_passes: int, source: str,
    ) -> list[dict[str, Any]]:
        """One row per named plant and month. passes[plant][month] = (clear passes, hot passes)."""
        rows = []
        for p in self.plants:
            mean = means.get(p.plant_id, {}).get(p.month)
            clear, hot = passes.get(p.plant_id, {}).get(p.month, (0, 0))
            state = None
            if mean is not None and clear >= min_clear_passes:
                state = "INACTIVE" if mean < inactive_below else "ACTIVE"
            rows.append({
                "check_type": "named_plant", "month": p.month, "plant_id": p.plant_id, "engine_month_mean": mean,
                "clear_passes": clear, "hot_passes": hot, "engine_state": state or "NO_VERDICT", "savant_state": p.savant_state,
                "agree": None if state is None else state == p.savant_state, "savant_note": p.note, **self._times(p, source),
            })
        return rows

    def _times(self, row: _Row, source: str) -> dict[str, Any]:
        end = month_end(row.month)
        article = datetime.combine(row.published, time(23, 59, 59), tzinfo=timezone.utc)
        return {"url": self.base + row.url + "/", "event_time_utc": end, "knowledge_time_utc": max(end, article),
                "generated_at_utc": utc_now(), "source_attribution": f"{source}; {self.attribution}"}
