"""Second sign-off gate: checks what is actually in output/*, not whether the code runs.

Every sum is worked out again here from the config and the daily rows, without calling the engine.
A missing file is a failure. Nothing is skipped quietly.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from orbital_cli.forecast import FOLDER, RECORD, changed_files, quarter_days
from orbital_core.models import EquityPeriod, resolve_equity_share

TIERS = {"TIER_1_SWIR_CLEAR", "TIER_2_SO2_AUGMENTED", "TIER_3_DARK_ENCLOSED_BLINDSPOT"}
STAMPS = ["event_time_utc", "knowledge_time_utc", "generated_at_utc", "source_attribution"]
LIVE_KEYS = ("AIRNOW_API_KEY", "NASA_FIRMS_MAP_KEY")
LIVE_MAX_AGE = pd.Timedelta(days=2)
MIN_DELIVERIES_2025 = 40  # SPEC section 5, criterion 3


class GateFailure(AssertionError):
    pass


def need(ok: bool, problem: str) -> None:
    if not ok:
        raise GateFailure(problem)


class Files:
    def __init__(self, root: Path):
        self.root = root

    def path(self, name: str) -> Path:
        found = self.root / name
        need(found.exists(), f"{name} is missing")
        return found

    def config(self, name: str) -> dict[str, Any]:
        return yaml.safe_load(self.path(f"config/{name}").read_text(encoding="utf-8"))

    def signals(self) -> dict[str, Any]:
        return yaml.safe_load(self.path("output/a1_quarterly_signals.yaml").read_text(encoding="utf-8"))

    def daily(self) -> pd.DataFrame:
        return pd.read_parquet(self.path("output/a1_daily_utilization.parquet"))


# ---- A1 --------------------------------------------------------------------
def atlas_keeps_every_plant(f: Files) -> str:
    plants = f.config("a1_global_atlas.yaml")["plants"]
    table = pd.read_csv(f.path("output/a1_observability_matrix.csv"))
    need(40 <= len(plants) <= 50, f"config lists {len(plants)} plants")
    need(sorted(table.plant_id) == sorted(p["plant_id"] for p in plants), f"{len(table)} rows for {len(plants)} plants")
    need(set(table.tier) <= TIERS and table.tier.notna().all(), "a plant has no valid tier")
    gates = ["tai_p90", "b12_peak_p90", "heat_score_p90", "hot_passes"]
    seen = table[table.clear_sky_passes > 0]
    need(seen[gates].notna().all().all(), "hot-pixel columns have gaps")
    need(table[["knowledge_time_utc", "generated_at_utc", "source_attribution"]].notna().all().all(), "a time or source is missing")
    return f"{len(table)}/{len(plants)} rows, {table.tier.value_counts().to_dict()}"


def atlas_carries_capacity(f: Files) -> str:
    atlas = f.config("a1_global_atlas.yaml")
    table = pd.read_csv(f.path("output/a1_observability_matrix.csv")).set_index("plant_id")
    listed = {p["plant_id"]: p["nameplate_capacity_tpy"] for p in atlas["plants"]}
    need(all(k and k > 0 for k in listed.values()), "a plant has no capacity in the config")
    need("nameplate_capacity_tpy" in table and (table.nameplate_capacity_tpy == pd.Series(listed)).all(), "CSV and config capacities differ")
    units: dict[str, float] = {}
    for u in atlas["issuer_units"]:
        units[u["plant_id"]] = units.get(u["plant_id"], 0) + u["nameplate_capacity_tpy"]
    need(all(listed[p] == k for p, k in units.items()), "issuer units do not add up to their plant")
    sites = f.config("a1_ground_truth_events.yaml")["sites"]
    need(all(s.get("nameplate_capacity_tpy", 0) > 0 for s in sites), "a benchmark site has no capacity")
    return f"{len(listed)} plants, {len(atlas['issuer_units'])} issuer units, {len(sites)} benchmark sites"


def process_of_each_series(f: Files) -> dict[tuple[str, str], str]:
    units = {("issuer_unit", u["unit_id"]): u["process"] for u in f.config("a1_global_atlas.yaml")["issuer_units"]}
    return units | {("benchmark", s["site_id"]): s["process"] for s in f.config("a1_ground_truth_events.yaml")["sites"]}


def variance_is_propagated(f: Files) -> str:
    """Works the filter out again from its own daily rows: growth by Q, no change without a reading, and the size of each correction."""
    cfg = f.config("engine_params.yaml")
    k, detection = cfg["kalman"], cfg["detection"]
    need(k["R_statutory"] < k["R_swir"] < k["R_viirs"] < k["R_so2"], "sensor noise is out of order")
    noise = {"VIIRS_NIGHT": k["R_viirs"], "SO2_DOWNWIND": k["R_so2"], "STATUTORY": k["R_statutory"]}
    longest = cfg["night_fire_silence"]["longest_while_running"]
    daily, process = f.daily(), process_of_each_series(f)
    core = ["z_mean", "z_var", "z_var_predicted", "kalman_gain", "low", "mid", "high", *STAMPS]
    need(daily[core].notna().all().all(), "a daily row has gaps")
    single = 0
    for (cohort, site), g in daily.groupby(["cohort", "site_id"]):
        g, name = g.sort_values("day").reset_index(drop=True), f"{cohort} {site}"
        need(pd.to_datetime(g.day).diff().dropna().eq(pd.Timedelta(days=1)).all(), f"{name}: a day is missing")
        var_before = np.r_[k["P_initial"], g.z_var.to_numpy()[:-1]]
        z_before = np.r_[k["z_initial"], g.z_mean.to_numpy()[:-1]]
        need(np.allclose(g.z_var_predicted, np.minimum(k["P_max"], var_before + k["Q"])), f"{name}: variance does not grow by Q")
        seen = (g.sensors_used != "").to_numpy()
        blind = g[~seen]
        need(np.allclose(blind.z_var, blind.z_var_predicted) and (blind.kalman_gain == 0).all(), f"{name}: an unobserved day was corrected")
        need(np.allclose(blind.z_mean, z_before[~seen]), f"{name}: the middle moved without a reading")
        need(((blind.z_var.to_numpy() > var_before[~seen]) | np.isclose(blind.z_var, k["P_max"])).all(), f"{name}: range did not widen")
        need((g[seen].z_var < g[seen].z_var_predicted).all() and (g[seen].kalman_gain > 0).all(), f"{name}: a reading did not narrow the range")
        last = -1
        for i in np.flatnonzero(seen):
            days, row, z, var = i - last, g.iloc[i], z_before[i], g.z_var_predicted[i]
            last = last if row.sensors_used == "VIIRS_SILENCE" else i  # silence is not a look at the plant
            if row.sensors_used == "S2_SWIR":
                rate = detection[process[(cohort, site)]]
                slope, prior = rate["p_det"] - rate["p_false"], min(var, z * (1 - z) + k["Q"] * days)
                chance = z * rate["p_det"] * (1 - rate["p_det"]) + (1 - z) * rate["p_false"] * (1 - rate["p_false"])
                r, gain = max(k["R_swir"], chance), slope * prior / (slope**2 * prior + chance)
                could_be = [np.clip(z + gain * (y - rate["p_false"] - slope * z), 0, 1) for y in (0, 1)]
            elif row.sensors_used in noise:
                slope = detection["so2"]["p_det"] - detection["so2"]["p_false"] if row.sensors_used == "SO2_DOWNWIND" else 1.0
                prior, r, could_be = var, noise[row.sensors_used], None
            elif row.sensors_used == "VIIRS_SILENCE":
                slope, prior, r = 1.0, var, k["R_viirs"] * (longest[site] + 1)
                could_be = [z * r / (var + r)]  # a pull toward 0, and a weak one
            else:
                continue
            share = slope**2 * prior / (slope**2 * prior + r)
            need(row.kalman_gain >= share - 1e-9, f"{name} {row.day}: gain does not follow the plan")
            need(share <= var / (var + r) + 1e-12, f"{name} {row.day}: range is narrower than with a direct sensor")
            if np.isclose(row.kalman_gain, share):  # otherwise two passes arrived on one day
                need(could_be is None or np.isclose(could_be, row.z_mean).any(), f"{name} {row.day}: the estimate does not follow from its reading")
                single += 1
        half = k["band_k"] * np.sqrt(g.z_var)
        need(np.allclose(g.low, (g.z_mean - half).clip(0, 1)) and np.allclose(g.high, (g.z_mean + half).clip(0, 1)), f"{name}: band is not z +/- k sqrt(P)")
    return f"{len(daily)} days in {daily.groupby(['cohort', 'site_id']).ngroups} series, {single} corrections recomputed"


def detection_is_frozen_from_2021_2022(f: Files) -> str:
    """The rates in the config must follow from the stored passes, and the passes from the allowed days."""
    cfg, baseline = f.config("engine_params.yaml"), f.config("a1_detection_baseline.yaml")
    rates = cfg["detection"]
    passes = pd.read_csv(f.path("diagnostics/a1_detection_passes.csv"))
    day = pd.to_datetime(passes.event_time_utc, format="ISO8601").dt.date
    need(day.min().year >= 2021 and day.max().year <= 2022, "a calibration pass lies outside 2021-2022")
    listed = {u["unit_id"]: u for u in baseline["units"]}
    for unit, days in day.groupby(passes.unit_id):
        spans = listed[unit]["running"]
        need(days.map(lambda d: any(s["start"] <= d <= s["end"] for s in spans)).all(), f"{unit}: a pass outside its running days")
    hits: dict[str, list[float]] = {}
    for unit, g in passes.groupby("unit_id"):
        rate = g.hot.mean()
        if listed[unit]["calibrates"] and len(g) >= baseline["min_clear_passes"] and rate >= cfg["state_space"]["min_reference_hit_rate"]:
            hits.setdefault(listed[unit]["process"], []).append(rate)
    for process, values in hits.items():
        need(abs(np.mean(values) - rates[process]["p_det"]) < 0.0006, f"{process}: config says {rates[process]['p_det']}, passes say {np.mean(values):.3f}")
    need(set(hits) == set(rates) - {"so2"}, "a process class has no calibration")
    so2 = pd.read_csv(f.path("diagnostics/a1_detection_so2_days.csv")).groupby(["site_id", "state"]).reading.mean().unstack()
    votes = so2[so2.running - so2.stopped >= cfg["so2"]["min_contrast"]]
    need(np.allclose([votes.running.mean(), votes.stopped.mean()], [rates["so2"]["p_det"], rates["so2"]["p_false"]], atol=0.0006), "SO2 rates do not follow from the stored days")
    daily = f.daily()
    fooled = set(so2.index) - set(votes.index)
    need(not daily[daily.site_id.isin(fooled)].sensors_used.str.contains("SO2").any(), "SO2 is used at a smelter where it cannot see a stop")
    return ", ".join(f"{p} {np.mean(v):.3f} from {len(v)} units" for p, v in sorted(hits.items())) + f"; SO2 not used at {', '.join(sorted(fooled))}"


def silent_streaks(nights: pd.DataFrame, min_satellites: int) -> pd.Series:
    """Nights in a row without a fire, from the rows of one unbroken period in order. Nights with too few satellites do not count."""
    quiet = (~nights.fire & (nights.satellites >= min_satellites)).astype(int)
    return quiet.groupby(nights.fire.cumsum()).cumsum()


def silence_is_frozen_and_rare(f: Files) -> str:
    """The limit must be the longest silence of 2021-2022 while running, and every silence reading must lie beyond it."""
    cfg = f.config("engine_params.yaml")
    limits, enough = cfg["night_fire_silence"]["longest_while_running"], cfg["night_fire_silence"]["min_satellites"]
    running = {u["unit_id"]: u["running"] for u in f.config("a1_detection_baseline.yaml")["units"]}
    isolated = {u["unit_id"] for u in f.config("a1_global_atlas.yaml")["issuer_units"] if u["viirs_isolates_unit"]}
    base = pd.read_csv(f.path("diagnostics/a1_silence_calibration.csv"))
    day = pd.to_datetime(base.day).dt.date
    need(day.min().year >= 2021 and day.max().year <= 2022, "a calibration night lies outside 2021-2022")
    measured = {}
    for unit, g in base.groupby("unit_id"):
        need(unit in isolated, f"{unit}: a neighbour shares its pixels")
        need(day[g.index].map(lambda d: any(s["start"] <= d <= s["end"] for s in running[unit])).all(), f"{unit}: a night outside its running days")
        if g.fire.mean() >= cfg["state_space"]["min_reference_hit_rate"]:
            measured[unit] = max(int(silent_streaks(p.sort_values("day"), enough).max()) for _, p in g.groupby("period_start"))
    need(measured == limits, f"config says {limits}, the nights of 2021-2022 say {measured}")
    daily = f.daily()
    daily["silence"] = daily.sensors_used.str.contains("VIIRS_SILENCE")
    need(set(daily[daily.silence].site_id) <= set(limits), "silence is read at a plant that did not qualify")
    window, count = pd.read_csv(f.path("diagnostics/a1_silence_window.csv"), parse_dates=["day"]), 0
    daily["day"] = pd.to_datetime(daily.day)
    for (cohort, site), g in daily[daily.site_id.isin(limits)].groupby(["cohort", "site_id"]):
        nights = window[(window.cohort == cohort) & (window.site_id == site)].set_index("day").sort_index()
        need(list(nights.index) == sorted(g.day), f"{cohort} {site}: nights and daily rows do not cover the same days")
        due = (silent_streaks(nights, enough) > limits[site]) & ~nights.fire & (nights.satellites >= enough)
        need((g.set_index("day").silence.sort_index() == due).all(), f"{cohort} {site}: a silence reading is missing or came too early")
        count += int(due.sum())
    return f"{measured} nights, {count} silence readings beyond that, all others stay without effect"


def blind_plants_keep_the_full_range(f: Files) -> str:
    daily = f.daily()
    seen = daily.assign(seen=daily.sensors_used != "").groupby(["cohort", "site_id"]).seen.transform("any")
    blind = daily[~seen]
    need("FCX_GRESIK_PT_SMELTING" in set(blind.site_id), "Gresik has readings, although no sensor can see it")
    need((blind.low == 0).all() and (blind.high == 1).all(), "a plant without readings has a narrowed range")
    return f"0 to 1 on every day at {', '.join(sorted(set(blind.site_id)))}"


def notices_pin_their_day(f: Files) -> str:
    events = [e for e in f.config("a1_statutory_events.yaml")["events"] if e["anchor"]]
    need(bool(events), "no statutory anchor is configured")
    daily, checked = f.daily(), 0
    daily["day"] = pd.to_datetime(daily.day).dt.date
    for e in events:
        rows = daily[daily.site_id.isin(e["unit_ids"]) & (daily.day == e["effective_date"])]
        need(len(rows) > 0 and rows.statutory_anchor_flag.all(), f"{e['event_id']} was not applied")
        need((rows.z_mean - e["reading"]).abs().max() < 0.02, f"{e['event_id']} did not pin the estimate")
        checked += len(rows)
    need(int(daily.statutory_anchor_flag.sum()) == checked, "an anchor was applied that is not in the config")
    return f"{len(events)} notice(s) applied on {checked} unit-days"


def tonnes_add_up(f: Files) -> str:
    cfg, signals = f.config("engine_params.yaml")["issuers"], f.signals()
    units = f.config("a1_global_atlas.yaml")["issuer_units"]
    daily = f.daily()
    daily = daily[daily.cohort == "issuer_unit"].copy()
    daily["day"] = pd.to_datetime(daily.day).dt.date
    parts = []
    for u in units:
        d = daily[daily.site_id == u["unit_id"]]
        need(len(d) > 0, f"{u['unit_id']} has no daily rows")
        schedule = [EquityPeriod(**e) for e in u["equity"]]
        weight = d.day.map(lambda day: resolve_equity_share(schedule, day)) * u["nameplate_capacity_tpy"] / cfg["days_per_year"]
        quarter = d.day.map(lambda day: f"{day.year}Q{(day.month + 2) // 3}")
        parts.append(pd.DataFrame({s: d[s] * weight for s in ("low", "mid", "high")}).assign(ticker=u["issuer_ticker"], quarter=quarter))
    again = pd.concat(parts).groupby(["ticker", "quarter"]).sum()
    need(set(cfg["tickers"]) == {"CLF", "FCX", "SCCO"} == set(signals["issuers"]), "an issuer is missing")
    count = 0
    for ticker, quarters in signals["issuers"].items():
        for q in quarters:
            p = q["equity_production_tonnes"]
            need(p is not None and None not in p.values(), f"{ticker} {q['quarter']} has no tonnes")
            need(0 <= p["low"] <= p["mid"] <= p["high"] and p["high"] > 0, f"{ticker} {q['quarter']} range is out of order")
            need(all(q.get(s) for s in STAMPS), f"{ticker} {q['quarter']} lacks a time or source")
            need(np.allclose([p["low"], p["mid"], p["high"]], again.loc[(ticker, q["quarter"])], rtol=1e-6), f"{ticker} {q['quarter']} does not match the daily rows")
            count += 1
    need(count == len(again), "a quarter is missing")
    return f"{count} issuer-quarters recomputed from daily rows"


def forecasts_are_untouched(f: Files) -> str:
    """Each stored forecast still has its checksum, was written after the quarter ended, and covers all issuers."""
    folders = sorted(p.parent for p in f.path(FOLDER).glob(f"*/{RECORD}"))
    need(bool(folders), "no live forecast is stored")
    for folder in folders:
        damaged = changed_files(folder)
        need(not damaged, f"{folder.name}: {', '.join(damaged)} changed after the freeze")
        record = yaml.safe_load((folder / RECORD).read_text(encoding="utf-8"))
        need(all(record.get(s) for s in STAMPS), f"{folder.name} lacks a time or source")
        need(pd.Timestamp(record["generated_at_utc"]).date() > quarter_days(folder.name)[1], f"{folder.name} was written before the quarter ended")
        for ticker in f.config("engine_params.yaml")["issuers"]["tickers"]:
            p = record["issuers"][ticker]["equity_production_tonnes"]
            need(0 <= p["low"] <= p["mid"] <= p["high"], f"{folder.name} {ticker}: range is out of order")
    return ", ".join(f"{folder.name} unchanged" for folder in folders)


def savant_is_compared(f: Files) -> str:
    table = pd.read_csv(f.path("output/a1_savant_crosscheck.csv"))
    index, named = table[table.check_type == "monthly_index"], table[table.check_type == "named_plant"]
    both = index[index.engine_inactive_share.notna() & (index.savant_row_inactive_share.notna() | index.savant_global_inactive_share.notna())]
    need(len(both) >= 12, f"only {len(both)} months can be compared")
    need(not (index.article_check == "NOT_FOUND").any(), "a SAVANT number is not in its article")
    confirmed = int((index.article_check == "CONFIRMED").sum())
    need(confirmed >= 0.8 * len(index), f"only {confirmed} of {len(index)} months confirmed in the articles")
    need(len(named) > 0 and table[STAMPS].notna().all().all(), "named plants or time stamps are missing")
    return f"{len(both)} months compared, {confirmed} confirmed in the articles, {len(named)} named plant-months"


def reports_are_compared(f: Files) -> str:
    """The out-of-sample table must exist and belong to the current daily rows. It need not look good."""
    table = pd.read_csv(f.path("diagnostics/a1_report_check.csv"))
    need(set(table.year) == {2023, 2024, 2025} and table.reported.notna().all(), "years or reported figures are missing")
    units = {u["unit_id"]: u["nameplate_capacity_tpy"] for u in f.config("a1_global_atlas.yaml")["issuer_units"]}
    daily = f.daily()
    daily = daily[daily.cohort == "issuer_unit"]
    mid = daily.groupby([daily.site_id, pd.to_datetime(daily.day).dt.year]).mid.sum() / f.config("engine_params.yaml")["issuers"]["days_per_year"] / 1000
    need(all(np.isclose(r.mid, mid[(r.unit_id, r.year)] * units[r.unit_id]) for r in table.itertuples()), "the table is older than the daily rows, run check-reports")
    judged = table.same_direction.dropna().astype(str).eq("True")
    quarters = pd.read_csv(f.path("diagnostics/a1_report_check_quarterly.csv"))
    need(all(set(g.quarter) >= {"2026Q1", "2026Q2", "2026Q3"} for kind, g in quarters.groupby("kind") if kind != "level"), "a quarter of 2026 is not compared")
    need({"level", "direction", "state"} == set(quarters.kind), "a kind of quarterly comparison is missing")
    average = daily.groupby([daily.site_id, pd.to_datetime(daily.day).dt.to_period("Q").astype(str)]).mid.mean()
    states = quarters[quarters.kind == "state"]
    need(all(np.isclose(r.mid, average[(r.unit_id, r.quarter)]) for r in states.itertuples()), "the quarterly table is older than the daily rows, run check-reports")
    called = quarters[quarters.agrees.notna()]
    return (f"{len(table)} smelter-years, {int(table.inside_range.sum())} inside the range, direction right in {int(judged.sum())} of {len(judged)}; "
            f"2026 quarters: {int(called.agrees.astype(str).eq('True').sum())} of {len(called)} claims agree, {len(quarters) - len(called)} without a claim")


def chart_exists(f: Files) -> str:
    size = f.path("output/a1_ground_truth_curves.png").stat().st_size
    need(size > 100_000, "the chart file is too small to be real")
    return f"{size / 1e6:.1f} MB"


def blockers_are_declared(f: Files) -> str:
    """An unset key must show as [!] BLOCKED in TASKS.md. A tick needs fresh readings from both feeds on file."""
    tasks = f.path("TASKS.md").read_text(encoding="utf-8")
    line = next((l for l in tasks.splitlines() if re.match(r"- \[.\] ", l) and all(k in l for k in LIVE_KEYS)), None)
    need(line is not None, "TASKS.md has no live-key item")
    unset = [k for k in LIVE_KEYS if not os.getenv(k)]
    need(not unset or (line.startswith("- [!]") and "BLOCKED" in line), f"{', '.join(unset)} unset, but TASKS.md does not say BLOCKED")
    if not line.startswith("- [x]"):
        return f"unset and declared: {', '.join(unset)}" if unset else "both keys set, item not ticked"
    live = pd.read_csv(f.path("diagnostics/a1_live_feeds.csv"))
    age = pd.to_datetime(live.generated_at_utc, format="ISO8601", utc=True) - pd.to_datetime(live.last_utc, format="ISO8601", utc=True)
    fresh = live[(live.readings > 0) & (age <= LIVE_MAX_AGE)]
    need({"AIRNOW_SO2", "FIRMS_VIIRS_NIGHT"} <= set(fresh.feed), "ticked, but a live feed has no reading from the last two days")
    return ", ".join(f"{feed}: {int(g.readings.sum())} readings at {g.site_id.nunique()} plants" for feed, g in fresh.groupby("feed"))


# ---- A2 --------------------------------------------------------------------
def a2_series_stay_apart(f: Files) -> str:
    flow = pd.read_parquet(f.path("output/a2_adsb_flow_series.parquet"))
    stock = pd.read_parquet(f.path("output/a2_sar_stock_series.parquet"))
    need(len(flow) > 0 and len(stock) > 0, "a primary series is empty")
    need(not any(re.search("sar|gamma0|z_score", c) for c in flow.columns), "radar columns inside the flight series")
    need(not any(re.search("adsb|flight|deliver", c) for c in stock.columns), "flight columns inside the radar series")
    return f"{len(flow)} flight rows, {len(stock)} radar rows"


def a2_flights_are_daily(f: Files) -> str:
    step = f.config("engine_params.yaml")["a2"]["adsb"].get("sample_every_days", 1)
    need(step == 1, f"flights are still sampled one day in {step}")
    return "every day"


def a2_deliveries_are_caught(f: Files) -> str:
    flow = pd.read_parquet(f.path("output/a2_adsb_flow_series.parquet"))
    dates = pd.to_datetime(flow["flight_date"])
    column = next((c for c in ("delivery_departures_seen", "delivery_departures_low") if c in flow), None)
    need(column is not None, "no delivery count column")
    caught = int(flow.loc[dates.dt.year == 2025, column].sum())
    need(caught >= MIN_DELIVERIES_2025, f"{caught} deliveries caught in 2025, need {MIN_DELIVERIES_2025}")
    return f"{caught} deliveries in 2025"


def a2_conservation_is_filled(f: Files) -> str:
    return f"{_rows(f, 'output/a2_conservation_diagnostics.parquet')} rows"


def a2_zeebrugge_is_filled(f: Files) -> str:
    return f"{_rows(f, 'output/a2_zeebrugge_ais_series.parquet')} rows"


def _rows(f: Files, name: str) -> int:
    count = len(pd.read_parquet(f.path(name)))
    need(count > 0, f"{name} is empty")
    return count


A1_GATES: list[Callable[[Files], str]] = [
    atlas_keeps_every_plant, atlas_carries_capacity, detection_is_frozen_from_2021_2022, silence_is_frozen_and_rare,
    variance_is_propagated, blind_plants_keep_the_full_range, notices_pin_their_day, tonnes_add_up, reports_are_compared,
    forecasts_are_untouched, savant_is_compared, chart_exists, blockers_are_declared,
]
A2_GATES: list[Callable[[Files], str]] = [
    a2_series_stay_apart, a2_flights_are_daily, a2_deliveries_are_caught, a2_conservation_is_filled, a2_zeebrugge_is_filled,
]


def verify_gates(root: Path, scope: str | None = None) -> int:
    """0 only when every check in scope passes. Without a scope, A1 and A2 must both pass."""
    gates = {"a1": A1_GATES, "a2": A2_GATES, None: A1_GATES + A2_GATES}[scope]
    files, failures = Files(root), 0
    for gate in gates:
        try:
            verdict, detail = "PASS", gate(files)
        except GateFailure as exc:
            verdict, detail, failures = "FAIL", str(exc), failures + 1
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            verdict, detail, failures = "FAIL", f"unexpected layout: {type(exc).__name__}: {exc}", failures + 1
        print(f"{verdict}  {gate.__name__:28s} {detail}")
    print(f"verify-gates {scope or 'a1 + a2'}: {len(gates) - failures} of {len(gates)} checks passed")
    return 1 if failures else 0
