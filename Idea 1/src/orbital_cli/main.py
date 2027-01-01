"""Command line: benchmark-a1, atlas-scan, unit-check, run-a1 (P0), run-a2 (P1) and verify-gates."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from orbital_cli.a2 import run_a2
from orbital_cli.detection import calibrate, night_rows
from orbital_cli.forecast import freeze_forecast
from orbital_cli.live_feeds import check_live
from orbital_cli.report_check import check_reports
from orbital_cli.verify_gates import verify_gates
from orbital_core.env import load_env_file
from orbital_core.geometry import compute_distance_km, compute_forward_azimuth_deg
from orbital_core.http_client import make_client
from orbital_core.models import DailyUtilization, EquityPeriod, IssuerQuarter, QuarterlySignal, utc_now
from pyrosmelt import engine
from pyrosmelt.adapters.airnow_live import AirNowLiveAdapter
from pyrosmelt.adapters.eea_so2 import EeaSo2Adapter
from pyrosmelt.adapters.epa_aqs_so2 import EpaAqsSo2Adapter
from pyrosmelt.adapters.nasa_firms import NasaFirmsAdapter
from pyrosmelt.adapters.noaa_asos_wind import NoaaAsosWindAdapter
from pyrosmelt.adapters.savant_benchmark import SavantBenchmarkAdapter, agreement, inactive_share, monthly_means
from pyrosmelt.adapters.sentinel2_swir import ATTRIBUTION as S2_ATTRIBUTION
from pyrosmelt.adapters.sentinel2_swir import Sentinel2SwirAdapter
from pyrosmelt.adapters.statutory_events import SourceStatus, StatutoryEventsAdapter, StatutoryNotice
from pyrosmelt.plots import plot_ground_truth, plot_observability

ROOT = Path(__file__).resolve().parents[2]
CACHE, OUTPUT, DIAGNOSTICS = ROOT / "data_cache", ROOT / "output", ROOT / "diagnostics"
AIRNOW_RECENT_DAYS = 45
LIVE_KEYS = ("AIRNOW_API_KEY", "NASA_FIRMS_MAP_KEY")
ATLAS_TITLE = "Global Ex-China Blast Furnace & Primary Copper Smelter Atlas (N={n})"
logger = logging.getLogger("orbital_cli")


def load_yaml(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8"))


@dataclass
class SiteResult:
    site: dict[str, Any]
    passes: list[engine.S2Pass] = field(default_factory=list)
    reference_passes: list[engine.S2Pass] = field(default_factory=list)
    detections: list[engine.ViirsNightDetection] = field(default_factory=list)
    signals: dict[date, engine.So2WeekSignal] = field(default_factory=dict)
    reference_signals: dict[date, engine.So2WeekSignal] = field(default_factory=dict)
    ref_delta: float | None = None
    so2_unit: str = ""
    hit_rate: float | None = None
    optics_ok: bool = True
    fire_rate: float = 0.0
    fires_ok: bool = False
    satellites: dict[date, int] = field(default_factory=dict)
    anchors: list[engine.StatutoryAnchor] = field(default_factory=list)
    daily: list[DailyUtilization] = field(default_factory=list)
    daily_without_anchor: list[DailyUtilization] = field(default_factory=list)
    quarterly: list[QuarterlySignal] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class A1Results:
    sites: list[SiteResult]
    units: list[SiteResult]
    issuers: list[IssuerQuarter]
    savant_rows: list[dict[str, Any]]
    savant_summary: dict[str, Any]
    notices: list[StatutoryNotice]
    sources: list[SourceStatus]


def read_spans(start: date, end: date) -> list[tuple[date, date]]:
    """Cut a long window into past years plus quarters of the last year, so finished pieces are cached and reused."""
    if (end - start).days <= 366:
        return [(start, end)]
    edges = [date(y, 1, 1) for y in range(start.year + 1, end.year + 1)] + [date(end.year, m, 1) for m in (4, 7, 10)]
    starts = [start] + [d for d in edges if start < d <= end]
    return list(zip(starts, [d - timedelta(days=1) for d in starts[1:]] + [end]))


class A1Runner:
    """Wires the adapters to the engine. All maths stays in pyrosmelt.engine."""

    def __init__(self, client, today: date):
        self.config = load_yaml("engine_params.yaml")
        self.params = engine.EngineParams(**self.config)
        self.today = today
        events = load_yaml("a1_ground_truth_events.yaml")["sites"]
        self.statutory = StatutoryEventsAdapter(client, load_yaml("a1_statutory_events.yaml"))
        self.savant = SavantBenchmarkAdapter(client, load_yaml("a1_savant_reference.yaml"))
        fips = sorted({s["so2"]["station"][:6] for s in events if s["so2"] and s["so2"]["source"] == "epa"} | {"04-021"})
        so2 = self.config["so2"]
        self.s2 = Sentinel2SwirAdapter(client, self.params, self.config["sentinel2"], CACHE, today)
        self.firms = NasaFirmsAdapter(client, self.config["state_space"]["viirs_radius_km"], CACHE, load_yaml("a1_night_fire_areas.yaml"), today)
        self.epa = EpaAqsSo2Adapter(client, CACHE, fips)
        self.eea = EeaSo2Adapter(client, CACHE, so2["eea_utc_offset_hours"], so2["utd_publication_latency_hours"])
        self.airnow = AirNowLiveAdapter(client)
        self.wind = NoaaAsosWindAdapter(client, CACHE, self.config["wind"])

    async def so2_signals(self, site: dict, start: date, end: date, res: SiteResult) -> dict[date, engine.So2WeekSignal]:
        station = site["so2"]
        lead = start - timedelta(days=self.params.so2.trailing_days)
        if station["source"] == "eea":
            hours, warnings = await self.eea.fetch(site["site_id"], station["country"], station["station"], lead, end)
        else:
            hours, warnings = await self.epa.fetch(site["site_id"], station["station"], lead, end)
            if (self.today - end).days <= AIRNOW_RECENT_DAYS:
                live, _, more = await self.airnow.fetch(site["site_id"], site["lat"], site["lon"], start, end)
                digits = station["station"].replace("-", "")
                hours += [h for h in live if h.station_id.endswith(digits)]
                warnings = warnings + more
        res.warnings += warnings
        if not hours:
            return {}
        res.so2_unit = hours[0].unit
        wind, warnings = await self.wind.fetch(site["site_id"], site["lat"], site["lon"], site["asos_station"], lead, end)
        res.warnings += warnings
        bearing = compute_forward_azimuth_deg(site["lon"], site["lat"], station["lon"], station["lat"])
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        return {d: engine.compute_so2_signal(hours, wind, bearing, site["lon"], d, self.params.so2) for d in days}

    async def so2_over(self, site: dict, spans: list[dict[str, date]], res: SiteResult) -> dict[date, engine.So2WeekSignal]:
        """Daily signals over several periods. The first week of each is dropped, because it still looks back before the start."""
        lead, found = timedelta(days=self.params.so2.trailing_days), {}
        for s in spans:
            signals = await self.so2_signals(site, s["start"], s["end"], res)
            found |= {d: v for d, v in signals.items() if d >= s["start"] + lead}
        return found

    async def s2_over(self, site: dict[str, Any], spans: list[dict[str, date]]) -> tuple[list[engine.S2Pass], list[str]]:
        parts = await asyncio.gather(*(self.s2_passes(site, s["start"], s["end"]) for s in spans))
        return [p for passes, _ in parts for p in passes], sorted({w for _, warnings in parts for w in warnings})

    async def s2_passes(self, site: dict[str, Any], start: date, end: date) -> tuple[list[engine.S2Pass], list[str]]:
        where = (site["site_id"], site["lat"], site["lon"], site["core_radius_m"])
        parts = await asyncio.gather(*(self.s2.fetch(*where, a, b) for a, b in read_spans(start, end)))
        return [p for passes, _ in parts for p in passes], sorted({w for _, warnings in parts for w in warnings})

    async def fires(self, site: dict[str, Any], start: date, end: date) -> tuple[list[engine.ViirsNightDetection], list[str]]:
        return await self.firms.fetch(site["site_id"], site["lat"], site["lon"], start, end, site["firms_region"])

    async def night_fires(self, site: dict[str, Any], window: dict[str, date], reference: list[dict[str, date]], res: SiteResult) -> None:
        """Fires count only at a plant that shows them often while running, the same test that the optics must pass."""
        parts = await asyncio.gather(*(self.fires(site, s["start"], s["end"]) for s in reference))
        res.fire_rate = engine.night_fire_rate([d for found, _ in parts for d in found], [(s["start"], s["end"]) for s in reference], self.params.state_space)
        res.fires_ok = site["viirs_isolates_unit"] and res.fire_rate >= self.params.state_space.min_reference_hit_rate
        res.warnings += sorted({f"reference: {w}" for _, warnings in parts for w in warnings})
        if site["viirs_isolates_unit"] and not res.fires_ok:
            res.warnings.append(f"viirs_switched_off: night fires on only {res.fire_rate:.2f} of days while running")
            return
        res.detections, warnings = await self.fires(site, window["start"], window["end"])
        res.warnings += warnings
        if res.fires_ok:
            res.satellites = await self.firms.satellites_by_night(window["start"], window["end"], site["firms_region"])
        if res.detections and not res.fires_ok:
            res.warnings.append("viirs_cannot_separate_neighbouring_furnaces: detections logged, not used")

    async def run_site(self, site: dict[str, Any]) -> SiteResult:
        """One furnace or smelter: fetch every sensor, filter day by day, turn activity into equity tonnes."""
        res = SiteResult(site)
        window, reference = site["window"], site["running_reference"]
        (res.passes, w1), (res.reference_passes, w2), _ = await asyncio.gather(
            self.s2_passes(site, window["start"], window["end"]),
            self.s2_over(site, reference),
            self.night_fires(site, window, reference, res),
        )
        res.warnings += w1 + [f"reference: {w}" for w in w2]
        res.hit_rate = engine.optical_hit_rate(res.reference_passes)
        res.optics_ok = engine.optics_usable(res.reference_passes, self.params.state_space)
        if not res.optics_ok:
            res.warnings.append("optics_switched_off: this site rarely looks hot even while running")
        if site["so2"]:
            res.signals = await self.so2_signals(site, window["start"], window["end"], res)
            res.reference_signals = await self.so2_over(site, reference, res)
            res.ref_delta = engine.reference_delta(res.reference_signals.values(), self.params.so2)
            if not site["so2"].get("sees_stops", True):
                res.ref_delta = None
                res.warnings.append("so2_reads_the_same_when_stopped: readings logged, not used")
            elif res.ref_delta is None:
                res.warnings.append("so2_no_contrast_while_running: SO2 readings are not used for this site")
        else:
            res.warnings.append("so2_not_used_for_this_site")
        res.anchors = self.statutory.anchors(site["site_id"], window["start"], window["end"])

        def series(anchors: list[engine.StatutoryAnchor]) -> list[DailyUtilization]:
            return engine.run_daily_series(
                site["site_id"], window["start"], window["end"], res.passes if res.optics_ok else [],
                res.detections if res.fires_ok else [], res.signals,
                res.ref_delta, self.params, f"{S2_ATTRIBUTION}; NASA FIRMS; EPA AQS or EEA; NOAA ASOS or Open-Meteo",
                site["process"], anchors, res.satellites,
            )

        res.daily = series(res.anchors)
        res.daily_without_anchor = series([]) if res.anchors else []
        res.quarterly = engine.aggregate_quarterly(
            res.daily, [EquityPeriod(**e) for e in site["equity"]], site["nameplate_capacity_tpy"],
            self.config["issuers"]["days_per_year"], site["issuer_ticker"],
        )
        logger.info("%s done", site["site_id"])
        return res

    async def run_issuers(self) -> tuple[list[SiteResult], list[IssuerQuarter]]:
        """The 11 furnaces and smelters behind CLF, FCX and SCCO, all over one common window."""
        cfg = self.config["issuers"]
        window = {"start": cfg["window_start"], "end": self.today - timedelta(days=1)}
        running = {u["unit_id"]: u["running"] for u in load_yaml("a1_detection_baseline.yaml")["units"]}
        units = [
            {**u, "site_id": u["unit_id"], "window": window, "running_reference": running[u["unit_id"]]}
            for u in load_yaml("a1_global_atlas.yaml")["issuer_units"] if u["issuer_ticker"] in cfg["tickers"]
        ]
        results = list(await asyncio.gather(*(self.run_site(u) for u in units)))
        return results, engine.rollup_issuers((r.site["product"], q) for r in results for q in r.quarterly)

    async def run_savant(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Our monthly idle share of copper capacity against SAVANT, using Sentinel-2 only."""
        cfg = self.config["savant"]
        start, end = cfg["window_start"], self.today.replace(day=1) - timedelta(days=1)
        plants = [p for p in load_yaml("a1_global_atlas.yaml")["plants"] if p["type"] == "primary_copper_smelter"]
        found, confirmed = await asyncio.gather(
            asyncio.gather(*(self.s2_passes({**p, "site_id": p["plant_id"]}, start, end) for p in plants)),
            self.savant.confirm_published(),
        )
        means, counts, hit_rates = {}, {}, {}
        for plant, (passes, _) in zip(plants, found):
            pid = plant["plant_id"]
            clear = [p for p in passes if p.is_clear]
            hit_rates[pid] = engine.optical_hit_rate(clear)
            if engine.optics_usable(clear, self.params.state_space):
                daily = engine.run_daily_series(pid, start, end, clear, [], {}, None, self.params, S2_ATTRIBUTION, plant["type"])
                means[pid] = monthly_means(daily)
            per_month = Counter(f"{p.event_time_utc:%Y-%m}" for p in clear)
            hot = Counter(f"{p.event_time_utc:%Y-%m}" for p in clear if p.hot_pixel_count > 0)
            counts[pid] = {m: (n, hot[m]) for m, n in per_month.items()}
        ours = inactive_share(means, {p["plant_id"]: p["nameplate_capacity_tpy"] for p in plants})
        index = self.savant.crosscheck_index(ours, len(means), confirmed, S2_ATTRIBUTION)
        named = self.savant.crosscheck_plants(means, counts, cfg["inactive_below"], cfg["min_clear_passes"], S2_ATTRIBUTION)
        judged = [r for r in named if r["agree"] is not None]
        summary = {
            "against_rest_of_world": agreement(ours, {m.month: m.row for m in self.savant.months}).model_dump(),
            "against_global": agreement(ours, {m.month: m.global_ for m in self.savant.months}).model_dump(),
            "named_plant_months": len(named), "with_a_verdict": len(judged), "agreeing": sum(r["agree"] for r in judged),
            "smelters_in_our_index": sorted(means), "smelters_left_out": {p: r for p, r in hit_rates.items() if p not in means},
        }
        return index + named, summary

    async def scan_plant(self, plant: dict[str, Any]) -> dict[str, Any]:
        cfg, station = self.config["atlas"], plant["so2_station"]
        passes, warnings = await self.s2.fetch(
            plant["plant_id"], plant["lat"], plant["lon"], plant["core_radius_m"], cfg["window_start"], cfg["window_end"]
        )
        covering = [p for p in passes if p.is_valid]  # drops swath-edge tiles that hold no pixels over the plant
        clear = [p for p in covering if p.is_clear and p.tai_max is not None]
        p90 = lambda values: float(np.percentile(values, 90)) if values else None
        tai, b12, heat = (p90([getattr(p, k) for p in clear]) for k in ("tai_max", "b12_peak", "heat_score"))
        km = compute_distance_km(plant["lon"], plant["lat"], station["lon"], station["lat"]) if station else None
        tier = engine.classify_tier(len(clear), tai, b12, heat, km, self.params.atlas)
        hot = [p for p in clear if p.hot_pixel_count > 0]
        logger.info("%-24s passes %3d clear %3d hot %3d %s", plant["plant_id"], len(covering), len(clear), len(hot), tier)
        rounded = lambda v, n=4: None if v is None else round(v, n)
        return {
            "plant_id": plant["plant_id"], "name": plant["name"], "country": plant["country"], "region": plant["region"],
            "type": plant["type"], "lat": plant["lat"], "lon": plant["lon"],
            "issuer_ticker": plant["issuer_ticker"], "nameplate_capacity_tpy": plant["nameplate_capacity_tpy"],
            "capacity_basis": plant["capacity_basis"],
            "plant_complex_heat_visible": tier == "TIER_1_SWIR_CLEAR", "tier": tier,
            "listed_passes": len(passes), "covering_passes": len(covering), "clear_sky_passes": len(clear),
            "clear_sky_ratio": rounded(len(clear) / len(covering)) if covering else None,
            "hot_passes": len(hot), "hot_ratio_of_clear": rounded(len(hot) / len(clear)) if clear else None,
            "tai_p90": rounded(tai), "b12_peak_p90": rounded(b12), "heat_score_p90": rounded(heat),
            "so2_station_id": station["id"] if station else None, "so2_station_network": station["network"] if station else None,
            "so2_station_km": rounded(km, 2), "registry_status": plant["status_note"],
            "event_time_utc": max((p.event_time_utc for p in passes), default=None),
            "knowledge_time_utc": max((p.knowledge_time_utc for p in passes), default=None),
            "generated_at_utc": utc_now(),
            "source_attribution": f"{S2_ATTRIBUTION}; {plant['coordinate_source']}; {plant['capacity_source']}; EPA AQS; EEA",
            "is_valid": bool(covering) and not warnings,
            "warnings": "; ".join(warnings + sorted({w.split(":")[0] for p in passes for w in p.warnings if not p.is_valid})),
        }


def daily_rows(cohort: str, r: SiteResult) -> list[dict[str, Any]]:
    return [
        {"cohort": cohort, **d.model_dump(exclude={"utilization", "warnings", "sensors_used"}), **d.utilization.model_dump(),
         "sensors_used": "+".join(d.sensors_used)}
        for d in r.daily
    ]


def write_benchmarks(a1: A1Results) -> None:
    OUTPUT.mkdir(exist_ok=True)
    DIAGNOSTICS.mkdir(exist_ok=True)
    results, min_frp = a1.sites, load_yaml("engine_params.yaml")["state_space"]["viirs_min_frp_mw"]
    rows = []
    for r in results:
        for period, passes in (("window", r.passes), ("running_reference", r.reference_passes)):
            rows += [{"period": period, **p.model_dump(exclude={"generated_at_utc"})} for p in passes]
    pd.DataFrame(rows).to_csv(DIAGNOSTICS / "a1_benchmark_passes.csv", index=False)
    pd.DataFrame(
        [{"site_id": r.site["site_id"], "period": period, "day": d, "unit": r.so2_unit, **s.model_dump()}
         for r in results for period, days in (("window", r.signals), ("running_reference", r.reference_signals))
         for d, s in days.items()]
    ).to_csv(DIAGNOSTICS / "a1_benchmark_so2_weekly.csv", index=False)
    pd.DataFrame(
        [{**v.model_dump(exclude={"generated_at_utc", "warnings"}), "used_in_estimate": r.fires_ok}
         for r in results for v in r.detections]
    ).to_csv(DIAGNOSTICS / "a1_benchmark_viirs_nights.csv", index=False)
    pd.DataFrame(
        [row for cohort, group in (("benchmark", results), ("issuer_unit", a1.units)) for r in group if r.fires_ok
         for row in night_rows({"cohort": cohort, "site_id": r.site["site_id"]}, r.daily[0].day, r.daily[-1].day, r.detections,
                               r.satellites, min_frp)]
    ).to_csv(DIAGNOSTICS / "a1_silence_window.csv", index=False)
    pd.DataFrame(
        [{"cohort": cohort, "site_id": r.site["site_id"], "day": a.day, "with_notice": a.z_mean, "satellite_only": b.z_mean,
          "notice_day": a.statutory_anchor_flag}
         for cohort, group in (("benchmark", results), ("issuer_unit", a1.units)) for r in group
         for a, b in zip(r.daily, r.daily_without_anchor)]
    ).to_csv(DIAGNOSTICS / "a1_statutory_effect.csv", index=False)
    pd.DataFrame([s.model_dump() for s in a1.sources]).to_csv(DIAGNOSTICS / "a1_statutory_sources.csv", index=False)
    pd.DataFrame([n.model_dump(exclude={"warnings"}) for n in a1.notices if n.site_id != "UNMATCHED"]).to_csv(
        DIAGNOSTICS / "a1_statutory_live_notices.csv", index=False)
    (DIAGNOSTICS / "a1_savant_summary.yaml").write_text(yaml.safe_dump(a1.savant_summary, sort_keys=False), encoding="utf-8")
    pd.DataFrame(
        [row for cohort, group in (("benchmark", results), ("issuer_unit", a1.units)) for r in group for row in daily_rows(cohort, r)]
    ).to_parquet(OUTPUT / "a1_daily_utilization.parquet", index=False)
    pd.DataFrame(a1.savant_rows).to_csv(OUTPUT / "a1_savant_crosscheck.csv", index=False)
    by_ticker: dict[str, list] = {}
    for q in a1.issuers:
        by_ticker.setdefault(q.issuer_ticker, []).append(q.model_dump(mode="json"))
    quarters = lambda group: {r.site["site_id"]: [q.model_dump(mode="json") for q in r.quarterly] for r in group}
    header = (
        "# A1 quarterly signals. Shares and activity are decimals (0.32 = 32 percent), production is metric tonnes.\n"
        "# equity_production_tonnes = sum over days of equity share x nameplate capacity / 365.25 x activity estimate.\n"
        "# Steel is hot metal, copper is anode. Activity means visible heat or SO2, not throughput: use it to spot stops and restarts.\n"
        "# Checked against company reports 2023-2025, neither levels nor small yearly changes were reliable. See DIAGNOSTICS.md 6.4.\n"
        "# observed_day_share = share of days with a new reading. pit_safe=false means late-published SO2 was used.\n"
    )
    signals = {"issuers": by_ticker, "issuer_units": quarters(a1.units), "benchmark_sites": quarters(results)}
    (OUTPUT / "a1_quarterly_signals.yaml").write_text(header + yaml.safe_dump(signals, sort_keys=False), encoding="utf-8")
    plot_ground_truth(results, OUTPUT / "a1_ground_truth_curves.png")


def print_summary(r: SiteResult) -> None:
    clear = [p for p in r.passes if p.is_clear]
    ref = [p for p in r.reference_passes if p.is_clear]
    hot = lambda ps: sum(p.hot_pixel_count > 0 for p in ps)
    days = [s for s in r.signals.values() if s.delta is not None]
    print(f"\n{r.site['site_id']}  {r.site['window']['start']} to {r.site['window']['end']}")
    print(f"  passes {sum(p.is_valid for p in r.passes)}, clear {len(clear)}, hot {hot(clear)} | running reference: clear {len(ref)}, hot {hot(ref)}")
    print(f"  SO2 usable days {len(days)}/{len(r.daily)}, reference excess {r.ref_delta} {r.so2_unit}")
    rate = "n/a" if r.hit_rate is None else f"{r.hit_rate:.2f}"
    print(f"  hot on {rate} of clear passes while running, optics used {r.optics_ok}")
    print(f"  VIIRS night detections {len(r.detections)}, fire on {r.fire_rate:.2f} of days while running, VIIRS used {r.fires_ok}")
    for q in r.quarterly:
        u = q.utilization
        print(f"  {q.quarter}: {u.low:.2f} / {u.mid:.2f} / {u.high:.2f}  equity t {q.equity_production_tonnes.mid:,.0f}  {q.sensor_days}")
    for w in sorted(set(r.warnings)):
        print(f"  ! {w}")


def print_a1(a1: A1Results) -> None:
    for r in a1.sites + a1.units:
        print_summary(r)
    print("\nEquity production, tonnes (low / mid / high)")
    for q in a1.issuers:
        p = q.equity_production_tonnes
        print(f"  {q.issuer_ticker:5s}{q.quarter} {p.low:>12,.0f} {p.mid:>12,.0f} {p.high:>12,.0f}  days observed {q.observed_day_share:.2f}")
    print("\nOfficial notices")
    for s in a1.sources:
        print(f"  {s.source_id:28s}{s.status:9s}{s.detail}, {s.notices_read} read, {s.notices_matched} about atlas plants")
    print("\nSAVANT cross-check")
    for key, value in a1.savant_summary.items():
        print(f"  {key}: {value}")


async def benchmark_a1(only: list[str] | None, today: date) -> list[SiteResult]:
    sites = load_yaml("a1_ground_truth_events.yaml")["sites"]
    for key in LIVE_KEYS:
        print(f"{key}: {'set' if os.getenv(key) else 'UNSET, live feed BLOCKED'}")
    async with make_client() as client:
        runner = A1Runner(client, today)
        if only:
            results = list(await asyncio.gather(*(runner.run_site(s) for s in sites if s["site_id"] in only)))
            for r in results:
                print_summary(r)
            return results
        results, (units, issuers), (notices, sources) = await asyncio.gather(
            asyncio.gather(*(runner.run_site(s) for s in sites)), runner.run_issuers(), runner.statutory.fetch_notices(),
        )
        savant_rows, summary = await runner.run_savant()  # afterwards, so it can reuse the smelter passes cached above
    a1 = A1Results(list(results), units, issuers, savant_rows, summary, notices, sources)
    print_a1(a1)
    write_benchmarks(a1)
    return a1.sites


async def atlas_scan(today: date) -> pd.DataFrame:
    plants = load_yaml("a1_global_atlas.yaml")["plants"]
    async with make_client() as client:
        runner = A1Runner(client, today)
        rows = await asyncio.gather(*(runner.scan_plant(p) for p in plants))
    table = pd.DataFrame(rows)
    if len(table) != len(plants) or set(table.plant_id) != {p["plant_id"] for p in plants}:
        raise RuntimeError("atlas-scan dropped plants")
    title = ATLAS_TITLE.format(n=len(table))
    table.insert(0, "atlas_title", title)
    OUTPUT.mkdir(exist_ok=True)
    table.to_csv(OUTPUT / "a1_observability_matrix.csv", index=False)
    plot_observability(table, title, OUTPUT / "a1_observability_matrix.png")
    print(table.groupby(["tier", "type"]).size().to_string())
    return table


async def unit_check(today: date) -> pd.DataFrame:
    """Can 20 m pixels tell neighbouring furnaces apart? One row per clear pass and box."""
    groups, rows = load_yaml("a1_ground_truth_events.yaml")["unit_groups"], []
    async with make_client() as client:
        runner = A1Runner(client, today)
        for g in groups:
            window = (g["window"]["start"], g["window"]["end"])
            found = await asyncio.gather(
                *(runner.s2.fetch(u["unit_id"], u["lat"], u["lon"], u["side_m"], *window, shape="square") for u in g["units"])
            )
            passes = {u["unit_id"]: p for u, (p, _) in zip(g["units"], found)}
            for name, ps in passes.items():
                clear = [p for p in ps if p.is_clear]
                print(f"{name}: clear {len(clear)}, hot {sum(p.hot_pixel_count > 0 for p in clear)}")
                rows += [{"group": g["group"], **p.model_dump(exclude={"generated_at_utc"})} for p in clear]
            names = list(passes)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    print(f"  {a} vs {b}: {engine.compare_units(passes[a], passes[b]).model_dump()}")
    table = pd.DataFrame(rows)
    DIAGNOSTICS.mkdir(exist_ok=True)
    table.to_csv(DIAGNOSTICS / "a1_unit_separation_passes.csv", index=False)
    return table


async def calibrate_detection(today: date) -> None:
    async with make_client() as client:
        await calibrate(A1Runner(client, today), load_yaml("a1_detection_baseline.yaml"), load_yaml("a1_global_atlas.yaml"),
                        load_yaml("a1_ground_truth_events.yaml")["sites"], DIAGNOSTICS)


async def check_live_feeds(today: date) -> None:
    async with make_client() as client:
        runner = A1Runner(client, today)
        sites = load_yaml("a1_ground_truth_events.yaml")["sites"]
        table = await check_live(runner.airnow, runner.firms, sites, DIAGNOSTICS, today, utc_now())
    print(table.drop(columns=["generated_at_utc", "source_attribution"]).to_string(index=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="orbital_cli")
    parser.add_argument("command", choices=[
        "benchmark-a1", "atlas-scan", "unit-check", "run-a1", "run-a2", "calibrate-detection", "check-reports", "check-live",
        "freeze-forecast", "verify-gates"])
    parser.add_argument("--quarter", help="freeze-forecast: the finished quarter to store, for example 2026Q4")
    parser.add_argument("--part", choices=["flow", "stock"], help="run-a2: fetch one series only, writes no output files")
    parser.add_argument("--only", nargs="*", help="benchmark-a1: site ids to run; prints results, writes no files")
    parser.add_argument("--scope", choices=["a1", "a2"], help="verify-gates: check one half only; without it both halves must pass")
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("ORBITAL_LOG", "WARNING"), format="%(levelname)s %(message)s")
    load_env_file(ROOT / ".env")
    today = utc_now().date()
    if args.command == "verify-gates":
        return verify_gates(ROOT, args.scope)
    if args.command == "calibrate-detection":
        asyncio.run(calibrate_detection(today))
        return 0
    if args.command == "freeze-forecast":
        print(freeze_forecast(ROOT, args.quarter, utc_now()))
        return 0
    if args.command == "check-live":
        asyncio.run(check_live_feeds(today))
        return 0
    if args.command == "check-reports":
        check_reports(ROOT, load_yaml("a1_global_atlas.yaml"), load_yaml("a1_reported_production.yaml"),
                      load_yaml("engine_params.yaml")["issuers"]["days_per_year"])
        return 0
    if args.command == "run-a2":
        parts = {args.part} if args.part else {"flow", "stock"}
        config, sites = load_yaml("engine_params.yaml")["a2"], load_yaml("a2_aprons.yaml")["sites"]
        asyncio.run(run_a2(config, sites, (CACHE, OUTPUT, DIAGNOSTICS), today, parts))
        return 0
    if args.command in ("benchmark-a1", "run-a1"):
        asyncio.run(benchmark_a1(args.only, today))
    if args.command in ("atlas-scan", "run-a1"):
        asyncio.run(atlas_scan(today))
    if args.command in ("unit-check", "run-a1"):
        asyncio.run(unit_check(today))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
