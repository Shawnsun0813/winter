"""Out-of-sample check: smelter output from the filter against what the companies reported, by year and by quarter.

Reads finished output files only. Nothing here goes back into the engine or the detection rates.
The naive guess "always running at full capacity" stands next to our estimate, because an estimate that cannot beat it
has added nothing.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from orbital_core.models import EquityPeriod, resolve_equity_share

CHECK_CSV, QUARTER_CSV = "a1_report_check.csv", "a1_report_check_quarterly.csv"


def yearly_output(daily: pd.DataFrame, units: list[dict[str, Any]], days_per_year: float) -> pd.DataFrame:
    """Thousand tonnes a year per unit at 100 percent ownership, plus the average equity share."""
    rows = []
    for u in units:
        d = daily[(daily.cohort == "issuer_unit") & (daily.site_id == u["unit_id"])].copy()
        d["day"] = pd.to_datetime(d.day).dt.date
        schedule, kt = [EquityPeriod(**e) for e in u["equity"]], u["nameplate_capacity_tpy"] / days_per_year / 1000
        d["year"], d["share"] = d.day.map(lambda x: x.year), d.day.map(lambda x: resolve_equity_share(schedule, x))
        for year, g in d.groupby("year"):
            rows.append({"ticker": u["issuer_ticker"], "unit_id": u["unit_id"], "year": year, "low": g.low.sum() * kt,
                         "mid": g.mid.sum() * kt, "high": g.high.sum() * kt, "always_on": len(g) * kt,
                         "share": g.share.mean(), "days_with_reading": int((g.sensors_used != "").sum())})
    return pd.DataFrame(rows)


def compare(years: pd.DataFrame, reported: dict[str, dict[int, float]]) -> pd.DataFrame:
    table = years[years.unit_id.isin(reported)].sort_values(["unit_id", "year"]).copy()
    table["reported"] = [reported[u].get(y) for u, y in zip(table.unit_id, table.year)]
    table = table[table.reported.notna()].copy()
    table["error"], table["always_on_error"] = table.mid / table.reported - 1, table.always_on / table.reported - 1
    table["inside_range"] = (table.low <= table.reported) & (table.reported <= table.high)
    by_unit = table.groupby("unit_id")
    table["change"], table["reported_change"] = by_unit.mid.pct_change(), by_unit.reported.pct_change()
    table["blind"] = by_unit.days_with_reading.transform("sum") == 0
    known = table.change.notna() & ~table.blind
    table["same_direction"] = ((table.change > 0) == (table.reported_change > 0)).where(known)
    return table


def quarterly_activity(daily: pd.DataFrame, units: list[dict[str, Any]], days_per_year: float) -> pd.DataFrame:
    """Average activity per unit and quarter, tonnes of a fully active quarter at 100 percent ownership, and days with a reading."""
    d = daily[daily.cohort == "issuer_unit"].copy()
    d["quarter"] = pd.to_datetime(d.day).dt.to_period("Q").astype(str)
    d["reading"] = d.sensors_used != ""
    table = d.groupby(["site_id", "quarter"]).agg(low=("low", "mean"), mid=("mid", "mean"), high=("high", "mean"), days=("day", "size"), readings=("reading", "sum"))
    capacity = {u["unit_id"]: u["nameplate_capacity_tpy"] / days_per_year for u in units}
    table["full_t"] = table.days * table.index.get_level_values("site_id").map(capacity)
    return table


def compare_quarters(activity: pd.DataFrame, reported: dict[str, Any]) -> pd.DataFrame:
    """Three kinds of rows, because the companies publish three kinds of facts.

    level      tonnes of one smelter against our tonnes.
    direction  change of a company total against a year and a quarter earlier, next to the change at the one plant we watch.
    state      the filing says running or reduced, against our average activity. A plant without readings makes no claim.
    """
    rows, year_ago = [], lambda q: f"{int(q[:4]) - 1}{q[4:]}"
    quarter_ago = lambda q: f"{q[:5]}{int(q[5]) - 1}" if q[5] != "1" else f"{int(q[:4]) - 1}Q4"
    for quarter in reported["quarters"]:
        for unit, figures in reported["smelter_t"].items():
            if quarter in figures:
                a, t = activity.loc[(unit, quarter)], figures[quarter]
                rows.append({"kind": "level", "unit_id": unit, "quarter": quarter, "low": a.low * a.full_t, "mid": a.mid * a.full_t, "high": a.high * a.full_t,
                             "always_on": a.full_t, "reported": t, "error": a.mid * a.full_t / t - 1, "always_on_error": a.full_t / t - 1,
                             "agrees": bool(a.low * a.full_t <= t <= a.high * a.full_t)})
        for ticker, figures in reported["company_smelted_t"].items():
            unit = reported["company_plant"][ticker]
            for basis, earlier in (("year", year_ago(quarter)), ("quarter", quarter_ago(quarter))):
                if earlier in figures:
                    ours, theirs = activity.mid[(unit, quarter)] - activity.mid[(unit, earlier)], figures[quarter] / figures[earlier] - 1
                    called = abs(ours) >= reported["flat_below"]
                    rows.append({"kind": "direction", "unit_id": unit, "quarter": quarter, "against": f"{basis} earlier", "our_change": ours,
                                 "reported_change": theirs, "agrees": (ours > 0) == (theirs > 0) if called else None})
        for unit, words in reported["states"].items():
            a = activity.loc[(unit, quarter)]
            blind = activity.readings[unit].sum() == 0
            agrees = None if blind or words[quarter] != "running" else bool(a.mid >= 0.5)
            rows.append({"kind": "state", "unit_id": unit, "quarter": quarter, "low": a.low, "mid": a.mid, "high": a.high, "reported": words[quarter], "agrees": agrees})
    columns = ["kind", "unit_id", "quarter", "against", "low", "mid", "high", "always_on", "reported", "error", "always_on_error", "our_change", "reported_change", "agrees"]
    return pd.DataFrame(rows, columns=columns).sort_values(["kind", "unit_id", "quarter"], kind="stable", ignore_index=True)


def equity_totals(table: pd.DataFrame) -> pd.DataFrame:
    """Per company and year, at our equity share. Reported output is assumed even within the year."""
    parts = table[["ticker", "year"]].copy()
    for column in ("low", "mid", "high", "always_on", "reported"):
        parts[column] = table[column] * table.share
    return parts.groupby(["ticker", "year"]).sum()


def check_reports(root: Path, atlas: dict[str, Any], reported: dict[str, Any], days_per_year: float) -> None:
    daily = pd.read_parquet(root / "output" / "a1_daily_utilization.parquet")
    table = compare(yearly_output(daily, atlas["issuer_units"], days_per_year), reported["anode_kt"])
    table.to_csv(root / "diagnostics" / CHECK_CSV, index=False)
    shown = ["unit_id", "year", "low", "mid", "high", "reported", "error", "always_on_error", "inside_range", "change", "reported_change", "same_direction"]
    print(table[shown].round(3).to_string(index=False))
    print("\nEquity share, thousand tonnes\n" + equity_totals(table).round(0).to_string())
    for name, rows in (("smelters with readings", table[~table.blind]), ("all smelters", table)):
        judged = rows.same_direction.dropna()
        print(f"\n{name}: average miss {rows.error.abs().mean():.3f}, always-on guess {rows.always_on_error.abs().mean():.3f}, "
              f"inside range {int(rows.inside_range.sum())} of {len(rows)}, right direction {int(judged.sum())} of {len(judged)}")
    quarters = compare_quarters(quarterly_activity(daily, atlas["issuer_units"], days_per_year), reported["quarterly"])
    quarters.to_csv(root / "diagnostics" / QUARTER_CSV, index=False)
    print("\nBy quarter")
    for kind, rows in quarters.groupby("kind"):
        print(rows.dropna(axis=1, how="all").round(3).to_string(index=False) + "\n")
