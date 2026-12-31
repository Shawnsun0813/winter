"""run-a2: Boeing hub flights and apron radar, fetched, scored and saved as two separate series."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from aeroport_sar import engine
from aeroport_sar.adapters import adsb_lol, sentinel1_rtc
from aeroport_sar.adapters.adsb_lol import AdsbLolAdapter
from aeroport_sar.adapters.open_meteo_era5 import OpenMeteoEra5Adapter
from aeroport_sar.adapters.sentinel1_rtc import Sentinel1RtcAdapter
from aeroport_sar.plots import plot_dual_series
from orbital_core.http_client import make_client
from orbital_core.models import DualSeriesA2Output

logger = logging.getLogger(__name__)
WEATHER_LAG_DAYS = 6  # ERA5 is published about five days late


async def flow_series(client, config: dict, sites: list[dict], cache: Path, today: date) -> tuple[list, pd.DataFrame, pd.DataFrame]:
    """Panel 1. Returns (daily flows, one row per flight, one row per archive day)."""
    hubs = [s for s in sites if s["adsb_flow"]]
    adapter = AdsbLolAdapter(client, config, hubs, cache)
    params = engine.AdsbParams(**config)
    types, warnings = await adapter.fetch_types(set(config["new_build_types"]))
    for w in warnings:
        logger.warning(w)
    days = await asyncio.gather(*(adapter.fetch_day(d) for d in adapter.sample_days(today - timedelta(days=2))))
    hub_models = [engine.Hub(**h) for h in hubs]
    flights = {
        d.day: engine.classify_flights(
            [engine.Sighting(**r, aircraft_type=types.get(r["hex"], "")) for r in d.rows.to_dict("records")], hub_models, params)
        for d in days if d.available
    }
    flows = engine.daily_flows(flights, {d.day: d.warnings for d in days}, hub_models, params,
                               f"{adsb_lol.ATTRIBUTION}; {adsb_lol.TYPES_ATTRIBUTION}")
    listed = pd.DataFrame([{"flight_date": day, **f.model_dump()} for day, fs in flights.items() for f in fs])
    log = pd.DataFrame([{"day": d.day, "available": d.available, "snapshots_read": d.snapshots_read,
                         "payload_mb": round(d.payload_bytes / 1e6, 2), "warnings": "; ".join(d.warnings)} for d in days])
    return flows, listed, log


async def stock_series(client, config: dict, sites: list[dict], cache: Path, today: date) -> tuple[list, pd.DataFrame]:
    """Panel 2. Returns (scored dry passes, one summary row per site)."""
    radar, weather = Sentinel1RtcAdapter(client, config["sar"], cache), OpenMeteoEra5Adapter(client, cache)
    sar, gate = engine.SarParams(**config["sar"]), engine.DryGateParams(**config["dry_gate"])
    scored, summary = [], []
    for site in (s for s in sites if s["sar_stock"]):
        start, end = site.get("operational_start_date") or sar.archive_start, today - timedelta(days=WEATHER_LAG_DAYS)
        readings, warnings = await radar.fetch(site["site_id"], site["aprons"], start, end)
        hours, more = await weather.fetch(site["site_id"], site["lat"], site["lon"], start - timedelta(days=1), end) if readings else ({}, [])
        passes = engine.score_passes(readings, hours, sar, gate)
        scored += passes
        _, enl, _ = radar.net_apron(site["aprons"])
        summary.append({
            "site_id": site["site_id"], "enl": round(enl), "passes": len(readings),
            "readable": sum(r.is_valid and r.valid_share >= sar.min_valid_share for r in readings),
            "dry_passes": len(passes), "scored_passes": sum(p.z_score is not None for p in passes),
            "orbits": len({(p.orbit_state, p.relative_orbit) for p in passes}),
            "first": min((p.event_time_utc.date() for p in passes), default=None),
            "last": max((p.event_time_utc.date() for p in passes), default=None), "warnings": "; ".join(warnings + more),
        })
        logger.info("%s", summary[-1])
    return scored, pd.DataFrame(summary)


def _flat(rows: list, ranges: tuple[str, ...]) -> pd.DataFrame:
    """One plain column per low, mid and high, so any tool can open the file."""
    table = []
    for r in rows:
        row = r.model_dump(exclude=set(ranges))
        row["warnings"] = "; ".join(row["warnings"])
        for name in ranges:
            value = getattr(r, name)
            row |= {f"{name}_{k}": getattr(value, k) if value else None for k in ("low", "mid", "high")}
        table.append(row)
    return pd.DataFrame(table)


async def run_a2(config: dict[str, Any], sites: list[dict], folders: tuple[Path, Path, Path], today: date, parts: set[str]) -> None:
    cache, output, diagnostics = folders
    flows, flights, log, stock, summary = [], pd.DataFrame(), pd.DataFrame(), [], pd.DataFrame()
    async with make_client() as client:
        if "flow" in parts:
            flows, flights, log = await flow_series(client, config["adsb"], sites, cache, today)
        if "stock" in parts:
            stock, summary = await stock_series(client, config, sites, cache, today)
    if not log.empty:
        print(f"ADS-B: {int(log.available.sum())} of {len(log)} sampled days, {log.payload_mb.sum():.0f} MB in total, largest day {log.payload_mb.max()} MB")
        if not flights.empty:
            print(flights.groupby(["kind", flights.hub.fillna("origin unknown")]).size().to_string())
    if not summary.empty:
        print(summary.to_string(index=False))
    if parts != {"flow", "stock"}:
        return
    result = DualSeriesA2Output(adsb_flow_series=flows, sar_stock_series=stock)
    output.mkdir(exist_ok=True)
    diagnostics.mkdir(exist_ok=True)
    _flat(result.adsb_flow_series, ("test_flights", "delivery_departures")).to_parquet(output / "a2_adsb_flow_series.parquet", index=False)
    _flat(result.sar_stock_series, ("gamma0_vv_db", "z_score")).to_parquet(output / "a2_sar_stock_series.parquet", index=False)
    flights.assign(hex=flights.hex.map("{:06x}".format)).to_csv(diagnostics / "a2_flights.csv", index=False)
    log.to_csv(diagnostics / "a2_adsb_days.csv", index=False)
    summary.to_csv(diagnostics / "a2_sar_sites.csv", index=False)
    rolling = engine.rolling_total(flows, "test_flights", int(config["adsb"]["rolling_days"]))
    by_site = {s["site_id"]: [p for p in stock if p.site_id == s["site_id"]] for s in sites}
    trends = {k: engine.trailing_median(v, int(config["sar"]["trend_days"])) for k, v in by_site.items() if any(p.z_score for p in v)}
    events = [{**e, "date": str(e["date"])} for e in config["chart_events"]]
    plot_dual_series(result, rolling, trends, {s["site_id"]: s for s in sites}, events, output / "a2_dual_series_tearsheet.png")
