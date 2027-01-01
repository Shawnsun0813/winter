"""Stores the estimate for a finished quarter before the companies report it, so that it can be judged later.

The record is written once and never again. Its checksum file lets verify-gates notice any later change. Proof of the date
comes from outside: commit and push the folder before the company reports are out.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from orbital_core.models import EquityPeriod, resolve_equity_share

FOLDER, RECORD, DAILY, SUMS = "output/live_forecast", "forecast.yaml", "daily.csv", "SHA256SUMS"
INPUTS = ("config/engine_params.yaml", "config/a1_global_atlas.yaml", "config/a1_statutory_events.yaml", "src/pyrosmelt/engine.py")
SCORING = [
    "Compare the issuer and smelter tonnes with the first figure that the company publishes for this quarter.",
    "A figure inside low to high is a hit. Also give the miss of mid, next to the miss of always_on.",
    "Direction: sign of change_from_last_quarter and change_from_last_year against the reported change. Plants marked blind are not scored.",
    "No parameter may be changed between this record and its score.",
]


def text_hash(path: Path) -> str:
    """Line endings do not count, because git may change them on another computer."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def quarter_days(quarter: str) -> tuple[date, date]:
    year, number = int(quarter[:4]), int(quarter[5])
    start = date(year, 3 * number - 2, 1)
    return start, (start + timedelta(days=95)).replace(day=1) - timedelta(days=1)


def previous(quarter: str, steps: int) -> str:
    index = int(quarter[:4]) * 4 + int(quarter[5]) - 1 - steps
    return f"{index // 4}Q{index % 4 + 1}"


def unit_record(unit: dict[str, Any], daily: pd.DataFrame, quarter: str, days_per_year: float) -> dict[str, Any]:
    """Activity and tonnes of one furnace or smelter. Tonnes are at 100 percent ownership, as companies report them."""
    mine = daily[daily.site_id == unit["unit_id"]]
    now = mine[mine.quarter == quarter]
    kt = unit["nameplate_capacity_tpy"] / days_per_year
    seen = now[now.sensors_used != ""]
    change = lambda steps: float(now.mid.mean() - mine[mine.quarter == previous(quarter, steps)].mid.mean())
    return {
        "issuer_ticker": unit["issuer_ticker"], "product": unit["product"], "blind": bool((mine.sensors_used == "").all()),
        "activity": {s: float(now[s].mean()) for s in ("low", "mid", "high")},
        "tonnes_at_100_percent": {s: float(now[s].sum() * kt) for s in ("low", "mid", "high")},
        "always_on_tonnes": float(len(now) * kt),
        "equity_share_last_day": resolve_equity_share([EquityPeriod(**e) for e in unit["equity"]], now.day.max()),
        "change_from_last_quarter": change(1), "change_from_last_year": change(4),
        "days_judged_stopped": int((now.mid < 0.5).sum()),
        "lowest_day": {"day": now.day[now.mid.idxmin()], "mid": float(now.mid.min())},
        "days_with_reading": len(seen), "last_reading": seen.day.max() if len(seen) else None,
        "readings": {k: int(v) for k, v in seen.sensors_used.str.split("+").explode().value_counts().items()},
    }


def freeze_forecast(root: Path, quarter: str, now: datetime) -> Path:
    """Refuses to overwrite a record, and refuses a quarter that is not complete in the daily output."""
    folder = root / FOLDER / quarter
    if folder.exists():
        raise FileExistsError(f"{folder} is already frozen")
    config = yaml.safe_load((root / "config/engine_params.yaml").read_text(encoding="utf-8"))["issuers"]
    units = [u for u in yaml.safe_load((root / "config/a1_global_atlas.yaml").read_text(encoding="utf-8"))["issuer_units"]
             if u["issuer_ticker"] in config["tickers"]]
    daily = pd.read_parquet(root / "output/a1_daily_utilization.parquet")
    daily = daily[daily.cohort == "issuer_unit"].copy()
    daily["day"] = pd.to_datetime(daily.day).dt.date
    daily["quarter"] = daily.day.map(lambda d: f"{d.year}Q{(d.month + 2) // 3}")
    first, last = quarter_days(quarter)
    rows = daily[daily.quarter == quarter]
    complete = rows.groupby("site_id").day.nunique().reindex([u["unit_id"] for u in units]).eq((last - first).days + 1)
    if not complete.all():
        raise ValueError(f"{quarter} is not complete for {', '.join(complete.index[~complete])}")
    signals = yaml.safe_load((root / "output/a1_quarterly_signals.yaml").read_text(encoding="utf-8"))["issuers"]
    issuers = {}
    for ticker in config["tickers"]:
        q = next(q for q in signals[ticker] if q["quarter"] == quarter)
        issuers[ticker] = {k: q[k] for k in ("product", "units", "equity_production_tonnes", "equity_capacity_tonnes", "observed_day_share", "pit_safe")}
        issuers[ticker]["always_on_tonnes"] = issuers[ticker].pop("equity_capacity_tonnes")
    record = {
        "quarter": quarter, "kind": "live forecast, frozen before the companies reported this quarter",
        "event_time_utc": rows.event_time_utc.max().isoformat(), "knowledge_time_utc": rows.knowledge_time_utc.max().isoformat(),
        "generated_at_utc": now.isoformat(), "source_attribution": "; ".join(sorted(set(rows.source_attribution))),
        "scoring_rules": SCORING, "issuers": issuers,
        "units": {u["unit_id"]: unit_record(u, daily, quarter, config["days_per_year"]) for u in units},
        "inputs_sha256": {name: text_hash(root / name) for name in INPUTS},
    }
    folder.mkdir(parents=True)
    header = ("# Do not edit. Activity and shares are decimals, production is metric tonnes (steel: hot metal, copper: anode).\n"
              "# Issuer tonnes are at the equity share and cover only the plants listed, not the whole company.\n")
    (folder / RECORD).write_text(header + yaml.safe_dump(record, sort_keys=False), encoding="utf-8")
    rows.drop(columns=["cohort", "generated_at_utc"]).to_csv(folder / DAILY, index=False)
    (folder / SUMS).write_text("".join(f"{text_hash(folder / name)}  {name}\n" for name in (RECORD, DAILY)), encoding="utf-8")
    return folder


def changed_files(folder: Path) -> list[str]:
    """Names of stored files that no longer match their checksum."""
    lines = (folder / SUMS).read_text(encoding="utf-8").splitlines()
    return [name for digest, name in (line.split("  ") for line in lines) if not (folder / name).exists() or text_hash(folder / name) != digest]
