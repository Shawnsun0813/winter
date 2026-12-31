"""Command line: benchmark-a1, atlas-scan, unit-check, run-a1 (P0) and run-a2 (P1)."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from orbital_cli.a2 import run_a2
from orbital_core.geometry import compute_distance_km, compute_forward_azimuth_deg
from orbital_core.http_client import make_client
from orbital_core.models import EquityPeriod, utc_now
from pyrosmelt import engine
from pyrosmelt.adapters.airnow_live import AirNowLiveAdapter
from pyrosmelt.adapters.eea_so2 import EeaSo2Adapter
from pyrosmelt.adapters.epa_aqs_so2 import EpaAqsSo2Adapter
from pyrosmelt.adapters.nasa_firms import NasaFirmsAdapter
from pyrosmelt.adapters.noaa_asos_wind import NoaaAsosWindAdapter
from pyrosmelt.adapters.sentinel2_swir import ATTRIBUTION as S2_ATTRIBUTION
from pyrosmelt.adapters.sentinel2_swir import Sentinel2SwirAdapter
from pyrosmelt.plots import plot_ground_truth, plot_observability

ROOT = Path(__file__).resolve().parents[2]
CACHE, OUTPUT, DIAGNOSTICS = ROOT / "data_cache", ROOT / "output", ROOT / "diagnostics"
AIRNOW_RECENT_DAYS = 45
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
    daily: list[engine.DailyUtilization] = field(default_factory=list)
    quarterly: list[engine.QuarterlySignal] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class A1Runner:
    """Wires the adapters to the engine. All maths stays in pyrosmelt.engine."""

    def __init__(self, client, today: date):
        self.config = load_yaml("engine_params.yaml")
        self.params = engine.EngineParams(**self.config)
        self.today = today
        events = load_yaml("a1_ground_truth_events.yaml")["sites"]
        fips = sorted({s["so2"]["station"][:6] for s in events if s["so2"] and s["so2"]["source"] == "epa"} | {"04-021"})
        so2 = self.config["so2"]
        self.s2 = Sentinel2SwirAdapter(client, self.params, self.config["sentinel2"], CACHE, today)
        self.firms = NasaFirmsAdapter(client, self.config["state_space"]["viirs_radius_km"])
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

    async def run_site(self, site: dict[str, Any]) -> SiteResult:
        res = SiteResult(site)
        window, ref = site["window"], site["running_reference"]
        where = (site["site_id"], site["lat"], site["lon"])
        (res.passes, w1), (res.reference_passes, w2), (res.detections, w3) = await asyncio.gather(
            self.s2.fetch(*where, site["core_radius_m"], window["start"], window["end"]),
            self.s2.fetch(*where, site["core_radius_m"], ref["start"], ref["end"]),
            self.firms.fetch(*where, window["start"], window["end"], site["firms_region"], self.today),
        )
        res.warnings += w1 + [f"reference: {w}" for w in w2] + w3
        if site["so2"]:
            res.signals = await self.so2_signals(site, window["start"], window["end"], res)
            res.reference_signals = await self.so2_signals(site, ref["start"], ref["end"], res)
            res.ref_delta = engine.reference_delta(res.reference_signals.values(), self.params.so2)
            if res.ref_delta is None:
                res.warnings.append("so2_no_contrast_while_running: SO2 step disabled for this site")
        else:
            res.warnings.append("no_open_so2_feed_for_this_country")
        usable_fires = res.detections if site["viirs_isolates_unit"] else []
        if res.detections and not usable_fires:
            res.warnings.append("viirs_cannot_separate_neighbouring_furnaces: detections logged, not used")
        res.daily = engine.run_daily_series(
            site["site_id"], window["start"], window["end"], res.passes, usable_fires, res.signals,
            res.ref_delta, self.params, f"{S2_ATTRIBUTION}; NASA FIRMS; EPA AQS or EEA; NOAA ASOS or Open-Meteo",
        )
        res.quarterly = engine.aggregate_quarterly(res.daily, [EquityPeriod(**e) for e in site["equity"]])
        logger.info("%s done", site["site_id"])
        return res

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
            "source_attribution": f"{S2_ATTRIBUTION}; {plant['coordinate_source']}; EPA AQS; EEA",
            "is_valid": bool(covering) and not warnings,
            "warnings": "; ".join(warnings + sorted({w.split(":")[0] for p in passes for w in p.warnings if not p.is_valid})),
        }


def write_benchmarks(results: list[SiteResult]) -> None:
    OUTPUT.mkdir(exist_ok=True)
    DIAGNOSTICS.mkdir(exist_ok=True)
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
        [{**v.model_dump(exclude={"generated_at_utc", "warnings"}), "used_in_estimate": r.site["viirs_isolates_unit"]}
         for r in results for v in r.detections]
    ).to_csv(DIAGNOSTICS / "a1_benchmark_viirs_nights.csv", index=False)
    pd.DataFrame(
        [{**d.model_dump(exclude={"utilization", "warnings"}), **d.utilization.model_dump()} for r in results for d in r.daily]
    ).to_parquet(OUTPUT / "a1_daily_utilization.parquet", index=False)
    signals = {r.site["site_id"]: [q.model_dump(mode="json") for q in r.quarterly] for r in results}
    header = "# A1 quarterly signals. All values are decimals (0.32 = 32 percent). pit_safe=false means late-published SO2 was used.\n"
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
    print(f"  VIIRS night detections {len(r.detections)}")
    for q in r.quarterly:
        u = q.utilization
        print(f"  {q.quarter}: {u.low:.2f} / {u.mid:.2f} / {u.high:.2f}  {q.operator_days}")
    for w in sorted(set(r.warnings)):
        print(f"  ! {w}")


async def benchmark_a1(only: list[str] | None, today: date) -> list[SiteResult]:
    sites = load_yaml("a1_ground_truth_events.yaml")["sites"]
    async with make_client() as client:
        runner = A1Runner(client, today)
        chosen = [s for s in sites if not only or s["site_id"] in only]
        results = list(await asyncio.gather(*(runner.run_site(s) for s in chosen)))
    for r in results:
        print_summary(r)
    if not only:
        write_benchmarks(results)
    return results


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="orbital_cli")
    parser.add_argument("command", choices=["benchmark-a1", "atlas-scan", "unit-check", "run-a1", "run-a2"])
    parser.add_argument("--part", choices=["flow", "stock"], help="run-a2: fetch one series only, writes no output files")
    parser.add_argument("--only", nargs="*", help="benchmark-a1: site ids to run; prints results, writes no files")
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.getenv("ORBITAL_LOG", "WARNING"), format="%(levelname)s %(message)s")
    today = utc_now().date()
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
