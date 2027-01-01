"""How often does a running plant look hot? Measured once per process class, on 2021-2022 only.

Inputs: config/a1_detection_baseline.yaml, Sentinel-2 passes and SO2 monitors. Company production figures are not read
here, and tests/test_detection.py checks that they are not. The result is printed; a person freezes it in
config/engine_params.yaml. verify-gates then recomputes it from the CSV files written here.
The same command measures how long night fires can stay away while a plant runs (night_fire_silence).
"""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from pyrosmelt import engine

PASSES_CSV, SO2_CSV, NIGHTS_CSV = "a1_detection_passes.csv", "a1_detection_so2_days.csv", "a1_silence_calibration.csv"
UNITS_AT_ONCE = 2  # keeps memory low


def unit_places(atlas: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Where each unit stands. Issuer units win over whole plants with the same id."""
    plants = {p["plant_id"]: p for p in atlas["plants"]}
    return {**plants, **{u["unit_id"]: u for u in atlas["issuer_units"]}}


def optical_rates(passes: pd.DataFrame, min_clear: int, min_rate: float) -> pd.DataFrame:
    """Per unit: clear passes, hot passes, hit rate, and whether the unit has a vote in its class."""
    units = passes.groupby(["process", "unit_id", "calibrates"], as_index=False).agg(clear=("hot", "size"), hot=("hot", "sum"))
    units["hit_rate"] = units.hot / units.clear
    units["votes"] = units.calibrates & (units.clear >= min_clear) & (units.hit_rate >= min_rate)
    return units


def class_rates(units: pd.DataFrame) -> dict[str, float]:
    """One vote per unit."""
    return units[units.votes].groupby("process").hit_rate.mean().to_dict()


def so2_levels(days: pd.DataFrame, min_contrast: float) -> tuple[pd.DataFrame, dict[str, float]]:
    """Average reading on running and on stopped days, per smelter and for the class.

    A smelter whose monitor reads nearly the same in both states has no vote, and its SO2 must not be used.
    """
    sites = days.pivot_table(index="site_id", columns="state", values="reading", aggfunc="mean")
    sites["votes"] = sites.running - sites.stopped >= min_contrast
    return sites, sites.loc[sites.votes, ["running", "stopped"]].mean().to_dict()


def night_rows(unit: dict[str, Any], start: date, end: date, fires: list, satellites: dict[date, int], min_frp: float) -> list[dict[str, Any]]:
    """One row per day: how many satellites delivered data for the region, and whether a strong enough fire was seen."""
    lit = {f.event_time_utc.date() for f in fires if f.frp_mw >= min_frp}
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    return [{**unit, "day": d, "satellites": satellites.get(d, 0), "fire": d in lit} for d in days]


def longest_silences(nights: pd.DataFrame, params: engine.EngineParams) -> pd.DataFrame:
    """Per unit: share of running days with a fire, and the longest run of silent nights inside one running period."""
    rows = []
    for unit, g in nights.groupby("unit_id"):
        longest, first, last_day = 0, None, None
        for _, period in g.groupby("period_start"):
            streak = 0
            for r in period.sort_values("day").itertuples():
                before, streak = streak, engine.count_silence(streak, bool(r.fire), r.satellites, params.night_fire_silence)
                began = r.day if streak == 1 and before == 0 else began if streak else None
                if streak > longest:
                    longest, first, last_day = streak, began, r.day
        rate = g.fire.mean()
        rows.append({"unit_id": unit, "days": len(g), "fire_rate": rate, "votes": rate >= params.state_space.min_reference_hit_rate,
                     "longest_silence": longest, "from": first, "to": last_day})
    return pd.DataFrame(rows)


async def calibrate_silence(runner: Any, baseline: dict[str, Any], places: dict[str, dict[str, Any]], out: Path) -> None:
    """Only plants without a neighbouring furnace in the same pixels are measured."""
    rows = []
    for u in baseline["units"]:
        site = {**places[u["unit_id"]], "site_id": u["unit_id"]}
        if not site.get("viirs_isolates_unit"):
            continue
        for s in u["running"]:
            fires, problems = await runner.fires(site, s["start"], s["end"])
            if problems:
                raise RuntimeError(f"{u['unit_id']}: {problems}")
            satellites = await runner.firms.satellites_by_night(s["start"], s["end"], site["firms_region"])
            rows += night_rows({"unit_id": u["unit_id"], "period_start": s["start"]}, s["start"], s["end"], fires, satellites,
                               runner.params.state_space.viirs_min_frp_mw)
    nights = pd.DataFrame(rows)
    nights.to_csv(out / NIGHTS_CSV, index=False)
    print("\nNight fires while running, 2021-2022\n" + longest_silences(nights, runner.params).round(3).to_string(index=False))


async def calibrate(runner: Any, baseline: dict[str, Any], atlas: dict[str, Any], sites: list[dict[str, Any]], out: Path) -> None:
    places, gate = unit_places(atlas), asyncio.Semaphore(UNITS_AT_ONCE)

    async def unit_rows(u: dict[str, Any]) -> list[dict[str, Any]]:
        async with gate:
            passes, _ = await runner.s2_over({**places[u["unit_id"]], "site_id": u["unit_id"]}, u["running"])
        clear = [p for p in passes if p.is_clear and p.heat_score is not None]
        return [{"unit_id": u["unit_id"], "process": u["process"], "calibrates": u["calibrates"], "item_id": p.item_id,
                 "event_time_utc": p.event_time_utc, "hot": p.hot_pixel_count > 0} for p in clear]

    passes = pd.DataFrame([r for rows in await asyncio.gather(*(unit_rows(u) for u in baseline["units"])) for r in rows])
    out.mkdir(exist_ok=True)
    passes.to_csv(out / PASSES_CSV, index=False)

    by_id, rows = {s["site_id"]: s for s in sites}, []
    for site_id in dict.fromkeys(r["site_id"] for r in baseline["so2"]):
        found: dict[str, dict] = {"running": {}, "stopped": {}}
        for entry in (r for r in baseline["so2"] if r["site_id"] == site_id):
            signals = await runner.so2_over(by_id[site_id], entry["days"], _Notes())
            found[entry["state"]] |= {d: s for d, s in signals.items() if s.delta is not None}
        reference = engine.reference_delta(found["running"].values(), runner.params.so2)
        print(f"  SO2 {site_id}: running excess {reference}, usable days {len(found['running'])} running, {len(found['stopped'])} stopped")
        if reference is not None:
            rows += [{"site_id": site_id, "state": state, "day": d, "delta": s.delta, "reading": engine.so2_firing_score(s.delta, reference)}
                     for state, days in found.items() for d, s in days.items()]
    days = pd.DataFrame(rows, columns=["site_id", "state", "day", "delta", "reading"])
    days.to_csv(out / SO2_CSV, index=False)

    units = optical_rates(passes, baseline["min_clear_passes"], runner.params.state_space.min_reference_hit_rate)
    print(units.round(3).to_string(index=False))
    pooled = units[units.votes].groupby("process")[["hot", "clear"]].sum()
    print("\np_det, one vote per unit:", {k: round(v, 3) for k, v in class_rates(units).items()})
    print("for comparison, all passes pooled:", (pooled.hot / pooled.clear).round(3).to_dict())
    smelters, levels = so2_levels(days, runner.params.so2.min_contrast)
    print("\nSO2 average reading\n" + smelters.round(3).to_string())
    print("SO2 class rates:", {k: round(v, 3) for k, v in levels.items()})
    await calibrate_silence(runner, baseline, places, out)


class _Notes:
    """Collects what so2_signals wants to note about a site."""

    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.so2_unit = ""
