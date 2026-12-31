"""P1 runner. Reads the finished P0 table and fills only its two P1 columns. A P1 failure never changes P0."""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from reit_sno.adapters.albedo_check import AlbedoConfig, BuildingFootprintAdapter, SentinelAlbedoAdapter
from reit_sno.adapters.http import PoliteClient
from reit_sno.adapters.sno_extractor import is_new_pad
from reit_sno.adapters.weather_hail import HailConfig, NceiDailyAdapter, SpcHailAdapter, WeatherConfig
from reit_sno.models import RoofCheck

logger = logging.getLogger(__name__)

P1_COLUMNS = ["p1_roof_albedo_step_date", "p1_hail_hit_flag"]


def read_table(path: Path) -> pd.DataFrame:
    """Every cell as text, so writing the table back cannot change a P0 number."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def fill_p1_columns(path: Path, steps: list[date | None], hits: list[bool | None]) -> bool:
    """Returns True once the written table has been re-read and every P0 cell matches."""
    before = read_table(path)
    after = before.copy()
    after[P1_COLUMNS[0]] = ["" if v is None else str(v) for v in steps]
    after[P1_COLUMNS[1]] = ["" if v is None else str(v) for v in hits]
    draft = path.with_suffix(".p1.tmp")
    after.to_csv(draft, index=False)
    if not read_table(draft).drop(columns=P1_COLUMNS).equals(before.drop(columns=P1_COLUMNS)):
        raise RuntimeError(f"P1 would change P0 columns; {path.name} left as it was, see {draft.name}")
    os.replace(draft, path)
    return True


def not_eligible(label: str, box_sqft: str, roof: dict[str, Any] | None, config: AlbedoConfig) -> RoofCheck | None:
    if is_new_pad(label):
        return RoofCheck(status="NOT_ELIGIBLE_NEW_PAD", note="a new building has no old roof to compare with")
    if not box_sqft:
        return RoofCheck(status="NOT_ELIGIBLE_SIZE_UNKNOWN", note="the company does not disclose the box size")
    if float(box_sqft) < config.min_box_sqft:
        return RoofCheck(status="NOT_ELIGIBLE_TOO_SMALL", note=f"under {config.min_box_sqft:,.0f} sq ft")
    if roof is None:
        return RoofCheck(status="NO_ROOF_OUTLINE", note="no mapped building outline is configured")
    return None


async def run_p1(root: Path, http: PoliteClient) -> dict[str, Any]:
    table_path = root / "output" / "wsr_ue_sno_audit_table.csv"
    if not table_path.exists():
        raise RuntimeError("run-p0 must finish before run-p1")
    config = yaml.safe_load((root / "config" / "p1_enrichment.yaml").read_text(encoding="utf-8"))
    albedo_config = AlbedoConfig(**config["albedo"])
    now = datetime.now(timezone.utc)
    today, start = now.date(), date.fromisoformat(config["lookback_start"])
    table = read_table(table_path)
    places = pd.read_parquet(root / "data" / "reit_properties.parquet").set_index("property_id")

    weather = NceiDailyAdapter(http, WeatherConfig(**config["weather"]), root / "data_cache")
    spc = SpcHailAdapter(http, HailConfig(**config["hail"]), root / "data_cache")
    outlines = BuildingFootprintAdapter(http)
    sentinel = SentinelAlbedoAdapter(http, albedo_config, cache_path=root / "data_cache" / "roof_passes.json")
    problems: list[str] = []

    async def attempt(what: str, job: Any) -> Any:
        """P1 is optional: a failed source is logged and counted, and the run goes on."""
        try:
            return await job
        except Exception as exc:
            logger.warning("%s failed: %r", what, exc)
            problems.append(f"{what}: {exc!r}")
            return None

    located = {k: (places.lat[k], places.lon[k]) for k in table.property_id.unique() if pd.notna(places.lat[k])}
    reports = await attempt("SPC hail reports", spc.reports(start, today))
    delays = {k: await attempt(f"weather for {k}", weather.delay_days(*xy, today)) for k, xy in located.items()}
    hail = {k: spc.check(*xy, reports) for k, xy in located.items()} if reports is not None else {}

    async def roof_check(roof: dict[str, Any], xy: tuple[float, float]) -> RoofCheck:
        outline = await outlines.outline(roof["footprint_url"], roof["building_id"])
        cold = await weather.minimum_temperatures(*xy, start, today)
        return await sentinel.check(outline, start, today, cold)

    checked: dict[str, RoofCheck] = {}  # boxes under one roof share one check
    rows, steps, hits = [], [], []
    for box in table.itertuples():
        roof = next((r for r in config["roofs"] if r["property_id"] == box.property_id
                     and re.search(r["label_pattern"], box.anchor_box_label)), None)
        result = not_eligible(box.anchor_box_label, box.box_sqft, roof, albedo_config)
        if result is None:
            key = roof["building_id"]
            if key not in checked:
                checked[key] = await attempt(f"roof check for building {key}", roof_check(roof, located[box.property_id])) or RoofCheck(status="FAILED", note=problems[-1])
            result = checked[key]
        delay, storm = delays.get(box.property_id), hail.get(box.property_id)
        steps.append(result.step_date)
        hits.append(storm.hit if storm else None)
        rows.append({
            "ticker": box.ticker, "property_id": box.property_id, "anchor_box_label": box.anchor_box_label,
            **{f"roof_{k}": v for k, v in result.model_dump(exclude={'series'}).items()},
            **({f"weather_{k}": v for k, v in delay.model_dump().items()} if delay else {}),
            **({"hail_hit": storm.hit, "hail_hit_dates": "; ".join(map(str, storm.hit_dates)), "hail_max_size_in": storm.max_size_in,
                "hail_nearest_large_km": storm.nearest_large_hail_km} if storm else {}),
            "as_of_utc": now.isoformat(), "generated_at_utc": now.isoformat(),
            "source_attribution": "NOAA NCEI daily summaries; NOAA SPC hail reports; "
                                  f"{albedo_config.collection} via {albedo_config.stac_search_url}",
            "warnings": "" if box.property_id in located else "property has no coordinates, so weather and hail were not checked",
        })
    pd.DataFrame(rows).to_csv(root / "output" / "p1_enrichment.csv", index=False)
    series = [{"building_id": k, "date": d, "albedo": round(a, 4), "as_of_utc": now.isoformat(), "generated_at_utc": now.isoformat(),
               "source_attribution": f"{albedo_config.collection} via {albedo_config.stac_search_url}"} for k, v in checked.items() for d, a in v.series]
    pd.DataFrame(series).to_csv(root / "output" / "p1_roof_series.csv", index=False)
    unchanged = fill_p1_columns(table_path, steps, hits)

    summary = {
        "as_of_utc": now.isoformat(timespec="seconds"), "generated_at_utc": now.isoformat(timespec="seconds"),
        "source_attribution": [config["weather"]["daily_url"], config["hail"]["annual_url"], albedo_config.stac_search_url],
        "boxes": len(rows), "p0_cells_unchanged": unchanged,
        "roof": {"status_counts": dict(Counter(r["roof_status"] for r in rows)), "steps_found": sum(s is not None for s in steps),
                 "satellite_passes_listed": {k: v.passes_listed for k, v in checked.items()}},
        "weather": {"boxes_covered": sum(delays.get(r["property_id"]) is not None for r in rows)},
        "hail": {"boxes_covered": sum(h is not None for h in hits), "boxes_hit": sum(h is True for h in hits),
                 "reports_loaded": len(reports or []), "period": f"{start} to {today}"},
        "failures": problems,
    }
    (root / "output" / "p1_summary.yaml").write_text(yaml.safe_dump(summary, sort_keys=False, width=120), encoding="utf-8")
    return summary
