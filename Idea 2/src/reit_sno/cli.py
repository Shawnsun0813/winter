"""Command line: `reit-sno phase0-discover`, `run-p0`, `run-p1` and `render`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import yaml

from reit_sno import sno_engine as engine
from reit_sno.adapters.http import PoliteClient
from reit_sno.adapters.permit_tracker import confirmed_on_site, load_portals, PermitTracker, PortalRegistry
from reit_sno.adapters.sec_item2_parser import (
    ITEM2_PARSERS,
    CensusGeocoderAdapter,
    Filing,
    SecEdgarAdapter,
    stated_property_count,
)
from reit_sno.adapters.sno_extractor import SupplementalDisclosure, is_new_pad, parse_ue_supplemental
from reit_sno.models import PermitRecord, PropertyRecord, SnoBox, SnoBoxAuditRow
from reit_sno.spatial import distance_m
from reit_sno.taxonomy import TaxonomyRules, classify, classify_with_optional_llm, load_rules

logger = logging.getLogger("reit_sno")

CREDIT = "Drafted by Claude (Anthropic), based on the direction of Shixuan Sun."
RETAIL_KINDS = {"BUILDING", "MEP", "TCO_OR_CO"}


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def cache(self) -> Path:
        return self.root / "data_cache"

    @property
    def properties(self) -> Path:
        return self.root / "data" / "reit_properties.parquet"

    @property
    def output(self) -> Path:
        return self.root / "output"


def read_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def slug(ticker: str, name: str) -> str:
    return f"{ticker}-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}"


async def discover(paths: Paths, http: PoliteClient) -> dict[str, Any]:
    """Pull 3 live rows per portal and prove that every mapped column exists."""
    registry = load_portals(paths.config / "municipal_portals.yaml")
    tracker = PermitTracker(http, registry, date.today())

    async def check(key: str) -> tuple[str, dict[str, Any]]:
        portal = registry.portals[key]
        try:
            rows = await tracker.adapter(portal).sample(portal)
        except Exception as exc:  # one dead portal must not hide the state of the others
            logger.warning("%s: live check failed: %r", key, exc)
            return key, {"live": False, "error": repr(exc)}
        seen = {column for row in rows for column in row}
        # Socrata omits empty columns from a row, so an absent column is reported, not treated as fatal.
        absent = sorted({c for c in portal.fields.values() if c} - seen)
        return key, {
            "live": bool(rows), "sample_rows": len(rows), "mapped_columns_absent_in_sample": absent,
            "banned_columns_present": sorted(set(portal.banned_date_columns) & seen),
        }

    report = dict(await asyncio.gather(*(check(key) for key in registry.portals)))
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = {"checked_at_utc": stamp, "portals": report}
    (paths.config / "municipal_portals_verified.yaml").write_text(
        "# Written by `reit-sno phase0-discover`. Do not edit by hand.\n" + yaml.safe_dump(result, sort_keys=False),
        encoding="utf-8",
    )
    return result


async def build_properties(
    paths: Paths, sec: SecEdgarAdapter, census: CensusGeocoderAdapter, registry: PortalRegistry, now: datetime
) -> tuple[list[PropertyRecord], dict[str, Filing]]:
    universe = read_yaml(paths.config / "reit_universe.yaml")["reits"]
    seeds = read_yaml(paths.config / "property_address_seed.yaml")
    active = [t for t, r in universe.items() if r["active"]]

    async def load(ticker: str) -> tuple[Filing, str]:
        filing = await sec.latest(universe[ticker]["cik"], "10-K")
        return filing, await sec.document(filing)

    loaded = dict(zip(active, await asyncio.gather(*(load(t) for t in active))))
    drafts, addresses = [], {}
    for ticker, (filing, html) in loaded.items():
        parsed = ITEM2_PARSERS[ticker](html)
        stated = stated_property_count(ticker, html)
        if len(parsed) != stated:
            raise RuntimeError(f"{ticker}: parsed {len(parsed)} properties, the 10-K states {stated}")
        by_name = {s["name"]: s for s in seeds[ticker]}
        for item in parsed:
            seed = by_name.get(item.name)
            if seed is None:
                logger.warning("%s: no address seed for %r", ticker, item.name)
                seed = {"state": item.location}
            key = slug(ticker, item.name)
            drafts.append((ticker, key, item, seed, filing))
            if seed.get("street"):
                addresses[key] = (
                    seed["street"], seed.get("mail_city", seed["city"]), seed["state"], seed.get("zip", ""),
                )
    anchored = frozenset(key for _, key, _, seed, _ in drafts if "lat" in seed)
    located = await census.geocode(addresses, skip_retry=anchored)

    records = []
    for ticker, key, item, seed, filing in drafts:
        census_lon, census_lat, method = located.get(key, (None, None, "UNRESOLVED"))
        lon, lat, offset = census_lon, census_lat, None
        if "lat" in seed:  # Census points sit on the street, 50-260 m away, and one was 8 km off
            lon, lat, method = seed["lon"], seed["lat"], "SEED_COORDINATE"
            if census_lon is not None:
                offset = round(distance_m(lon, lat, census_lon, census_lat), 1)
                if offset > 400:
                    logger.warning("%s: census point is %.0f m from the parcel, parcel used", key, offset)
        place = f"{seed.get('city')}, {seed['state']}"
        portal = registry.for_city(seed.get("city"), seed["state"])
        records.append(
            PropertyRecord(
                ticker=ticker, property_id=key, property_name=item.name, street_address=seed.get("street"),
                city=seed.get("city"), state=seed["state"], postal_code=seed.get("zip"), gla_sqft=item.gla_sqft,
                lat=lat, lon=lon, county=seed.get("county"), apn_or_bbl=seed.get("apn_or_bbl"),
                permit_api_status=portal.platform if portal else "NO_PUBLIC_REST_PORTAL",
                permit_portal=portal.key if portal else None,
                permit_api_note=None if portal else registry.no_portal_notes.get(place, "No open permit API identified"),
                geocode_method=method, address_source=seed.get("source"),
                coordinate_source=seed.get("coordinate_source") or ("US Census geocoder" if lon is not None else None),
                census_lat=census_lat, census_lon=census_lon, census_offset_m=offset,
                permit_address_prefixes=seed.get("permit_address_prefixes", []), item2_location=item.location,
                source_attribution=f"SEC 10-K {filing.accession} Item 2 ({filing.url}); US Census geocoder",
                as_of_utc=datetime.fromisoformat(filing.period).replace(tzinfo=timezone.utc), generated_at_utc=now,
            )
        )
    return records, {t: f for t, (f, _) in loaded.items()}


def audit_row(
    box: SnoBox, prop: PropertyRecord, permits: list[PermitRecord], hint: dict[str, Any], project_yield: float,
    finance: engine.FinanceConfig, rules: TaxonomyRules, now: datetime,
) -> SnoBoxAuditRow:
    notes: list[str] = []
    today = now.date()
    pattern = hint.get("pattern")
    mine = [p for p in permits if pattern and re.search(pattern, p.description, re.IGNORECASE)]
    if mine:  # pull in sibling trades and certificates filed under the same job
        jobs = {p.project_id for p in mine}
        mine = [p for p in permits if p.project_id in jobs]
    stage, clock = engine.derive_stage(mine, today, finance), today
    if stage.permit_id is None:
        clock = box.disclosed_as_of
        stage = engine.stage_from_spend(box.incurred_cost_usd, box.estimated_gross_cost_usd, finance)
        notes.append("no permit tied to this box; stage read from disclosed spend, not from a city record")
    if mine and "inferred" in hint:
        notes.append(hint["inferred"])
    if not box.lease_not_commenced_listed:
        notes.append("active project, but the property table lists no lease as not commenced")
    if re.search(r"\(open\)", box.anchor_box_label):
        notes.append("part of this project is already open")
    if "spec tenant" in box.anchor_box_label:
        notes.append("part of this project is unleased (spec tenants)")

    evidence = " ".join(p.description for p in mine if p.kind != "SIGN")
    tier = classify_with_optional_llm(
        f"{box.anchor_box_label}. {evidence}", box.estimated_gross_cost_usd, rules, None, os.environ
    )
    size = box.box_sqft or hint.get("box_sqft")
    if is_new_pad(box.anchor_box_label):
        carry_sqft = 0.0  # a pad that is not built yet has no vacant box to carry
    elif size:
        carry_sqft = size
    else:
        carry_sqft = finance.default_box_sqft_for_carry
        notes.append("box size not disclosed; carry cost uses the default size")
    carry = carry_sqft * finance.vacant_carry_usd_per_sqft_yr / 12
    rent = box.estimated_gross_cost_usd * project_yield
    remaining = engine.roll_forward(engine.remaining_days(tier.tier, stage.stage, finance), (today - clock).days)
    tco = engine.cash_rent_dates(today, remaining, 0)
    cash = engine.cash_rent_dates(today, remaining, finance.free_rent_days)
    slippage = engine.slippage_days(cash, box.target_stabilization_quarter)
    if slippage.mid < 0:
        notes.append("model date is before management's target; the bands are generic, so this is not evidence of an early opening")
    return SnoBoxAuditRow(
        ticker=box.ticker, property_id=prop.property_id, anchor_box_label=box.anchor_box_label,
        vacated_tenant=box.vacated_tenant, box_sqft=size, annual_cash_base_rent_usd=round(rent, 2),
        rent_basis=f"IMPLIED: disclosed project cost x disclosed {project_yield:.2f} average yield; not a disclosed rent",
        ti_capex_usd=box.estimated_gross_cost_usd, ti_tier=tier.tier, ti_tier_basis=tier.reason,
        current_stage=stage.stage, stage_basis=stage.basis, permit_id=stage.permit_id,
        permit_issued_date=stage.permit_issued_date,
        days_elapsed=(today - stage.permit_issued_date).days if stage.permit_issued_date else None,
        band_clock_start=clock,
        expected_remaining_days=remaining, expected_tco_date_low=tco[0], expected_tco_date_mid=tco[1],
        expected_tco_date_high=tco[2], expected_cash_rent_quarter=engine.quarter_label(cash[1]),
        expected_cash_rent_quarter_low=engine.quarter_label(cash[0]),
        expected_cash_rent_quarter_high=engine.quarter_label(cash[2]),
        management_target_quarter=engine.quarter_label(engine.quarter_end(box.target_stabilization_quarter)),
        cash_rent_slippage_days=slippage,
        landlord_ti_irr=engine.landlord_ti_irr(box.estimated_gross_cost_usd, rent, carry, remaining, finance),
        gaap_straight_line_note=engine.GAAP_NOTE, as_of_utc=now, generated_at_utc=now,
        source_attribution=f"{box.source_attribution}; {prop.permit_portal or 'no permit portal'}; config/sno_finance.yaml",
        warnings=notes,
    )


def flat(row: SnoBoxAuditRow) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.model_dump(mode="json").items():
        if isinstance(value, dict):
            out |= {f"{key}_{part}": round(v, 4) for part, v in value.items()}
        else:
            out[key] = "; ".join(value) if isinstance(value, list) else value
    return out


def open_fitouts(permits: list[PermitRecord], props: dict[str, PropertyRecord], rules: TaxonomyRules) -> pd.DataFrame:
    """WSR publishes no signed-not-open list, so its open permits are listed as leads, not as SNO boxes."""
    rows = [
        {
            "property_name": props[p.property_id].property_name,
            "confirmed_on_site": confirmed_on_site(props[p.property_id], p), "permit_id": p.permit_id, "kind": p.kind,
            "raw_type": p.raw_type, "raw_status": p.raw_status, "issue_date": p.issue_date,
            "address": p.address, "description": p.description, "cost_usd": p.cost_usd,
            "ti_tier": classify(f"{p.raw_type} {p.description}", p.cost_usd, rules).tier, "portal": p.portal,
            "note": "OPEN PERMIT, NOT A DISCLOSED SNO LEASE",
        }
        for p in permits
        if p.is_valid and p.status == "OPEN" and p.kind in RETAIL_KINDS
    ]
    if not rows:
        return pd.DataFrame()
    # A permit within 180 m of two centers is listed once, under the center where it is confirmed on site.
    frame = pd.DataFrame(rows).sort_values("confirmed_on_site", ascending=False, kind="stable")
    return frame.drop_duplicates("permit_id").sort_values(["property_name", "issue_date"])


def recall_by_ticker(props: list[PropertyRecord], permits: dict[str, list[PermitRecord]]) -> dict[str, Any]:
    summary = {}
    for ticker in dict.fromkeys(p.ticker for p in props):
        mine = [p for p in props if p.ticker == ticker]
        queryable = [p for p in mine if p.permit_portal and (p.lat is not None or p.permit_portal == "prince_georges")]
        hits = [p for p in queryable if any(x.is_valid and x.kind in RETAIL_KINDS for x in permits[p.property_id])]
        sure = [
            p for p in hits
            if any(x.is_valid and x.kind in RETAIL_KINDS and confirmed_on_site(p, x) for x in permits[p.property_id])
        ]
        by_portal = {}
        for portal in sorted({p.permit_portal for p in mine if p.permit_portal}):
            group = [p for p in queryable if p.permit_portal == portal]
            by_portal[portal] = {
                "centers": len(group), "centers_with_hit": sum(p in hits for p in group),
                "centers_confirmed_on_site": sum(p in sure for p in group),
                "permits": sum(len(permits[p.property_id]) for p in group),
                "match_basis": dict(Counter(x.match_basis or "CERTIFICATE" for p in group for x in permits[p.property_id])),
            }
        summary[ticker] = {
            "properties_in_10k": len(mine),
            "geocode_methods": dict(Counter(p.geocode_method for p in mine)),
            "permit_api_status": dict(Counter(p.permit_api_status for p in mine)),
            "centers_queried": len(queryable), "centers_with_retail_permit": len(hits),
            "recall_of_queried": round(len(hits) / len(queryable), 4) if queryable else None,
            "recall_of_all_properties": round(len(hits) / len(mine), 4),
            "centers_confirmed_on_site": len(sure),
            "confirmed_recall_of_queried": round(len(sure) / len(queryable), 4) if queryable else None,
            "confirmed_recall_of_all_properties": round(len(sure) / len(mine), 4),
            "unique_permits": len({x.permit_id for p in mine for x in permits[p.property_id]}),
            "by_portal": by_portal,
        }
    return summary


async def run_p0(paths: Paths, http: PoliteClient) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    universe = read_yaml(paths.config / "reit_universe.yaml")
    registry = load_portals(paths.config / "municipal_portals.yaml")
    finance = engine.load_finance(paths.config / "sno_finance.yaml")
    rules = load_rules(paths.config / "architect_taxonomy.yaml")
    hints = read_yaml(paths.config / "sno_box_hints.yaml")
    sec = SecEdgarAdapter(http, universe["sec_user_agent"], paths.cache)
    census = CensusGeocoderAdapter(http)
    tracker = PermitTracker(http, registry, now.date())

    async def disclosure() -> SupplementalDisclosure:
        spec = universe["reits"]["UE"]["supplemental"]
        filing = await sec.latest(universe["reits"]["UE"]["cik"], spec["form"], spec["item"])
        name = await sec.exhibit_name(filing, spec["exhibit_pattern"])
        source = f"SEC {filing.form} {filing.accession} {name}, filed {filing.filed}"
        return parse_ue_supplemental(await sec.document(filing, name), source)

    (props, filings), sno = await asyncio.gather(
        build_properties(paths, sec, census, registry, now), disclosure()
    )
    paths.properties.parent.mkdir(exist_ok=True)
    pd.DataFrame([p.model_dump() for p in props]).to_parquet(paths.properties, index=False)

    failures: list[str] = []

    async def fetch(prop: PropertyRecord) -> tuple[str, list[PermitRecord]]:
        try:
            return prop.property_id, await tracker.permits_for(prop)
        except Exception as exc:  # a failed portal call is logged and counted, never silently zero
            logger.warning("%s: permit query failed: %r", prop.property_id, exc)
            failures.append(f"{prop.property_id}: {exc!r}")
            return prop.property_id, []

    try:
        await tracker.prefetch(props)
    except Exception as exc:
        logger.warning("combined portal request failed: %r", exc)
        failures.append(f"combined portal request: {exc!r}")
    permits = dict(await asyncio.gather(*(fetch(p) for p in props)))
    by_name = {(p.ticker, p.property_name): p for p in props}
    rows = []
    for box in sno.boxes:
        prop = by_name.get((box.ticker, box.property_name)) or by_name.get(
            (box.ticker, box.property_name.replace("Gateway Center", "Gateway").replace("Bergen Town Center", "Bergen Town Center - West"))
        )
        if prop is None:
            raise RuntimeError(f"no 10-K property for SNO box {box.project_label!r}")
        hint = hints.get(box.ticker, {}).get(box.project_label, {})
        rows.append(audit_row(box, prop, permits[prop.property_id], hint, sno.project_yield, finance, rules, now))

    paths.output.mkdir(exist_ok=True)
    pd.DataFrame([flat(r) for r in rows]).to_csv(paths.output / "wsr_ue_sno_audit_table.csv", index=False)
    wsr = [x for p in props if p.ticker == "WSR" for x in permits[p.property_id]]
    leads = open_fitouts(wsr, {p.property_id: p for p in props}, rules)
    leads.to_csv(paths.output / "wsr_open_permit_leads.csv", index=False)
    everything = [x.model_dump(mode="json") for group in permits.values() for x in group]
    pd.DataFrame(everything).to_parquet(paths.cache / "permits_matched.parquet", index=False)

    boxed = {b.property_name for b in sno.boxes}
    summary = {
        "as_of_utc": now.isoformat(timespec="seconds"), "generated_at_utc": now.isoformat(timespec="seconds"),
        "source_attribution": [f.url for f in filings.values()] + [sno.boxes[0].source_attribution],
        "filings": {t: {"accession": f.accession, "filed": str(f.filed), "period": f.period} for t, f in filings.items()},
        "wsr_status": universe["reits"]["WSR"]["status_note"],
        "recall": recall_by_ticker(props, permits),
        "permit_rows_dropped": dict(tracker.dropped), "permit_query_failures": failures,
        "sno": {
            "UE_boxes_audited": len(rows), "WSR_boxes_audited": 0,
            "WSR_reason": "WSR discloses no list of signed-not-open leases",
            "WSR_open_permit_leads": len(leads),
            "stage_from_city_permit": sum(r.permit_id is not None for r in rows),
            "stage_from_spend_proxy": sum(r.permit_id is None for r in rows),
            "projects_excluded": sno.excluded,
            "not_commenced_leases_without_project_cost": {k: v for k, v in sno.not_commenced.items() if k not in boxed and k.replace("Gateway", "Gateway Center") not in boxed},
            "disclosed_pipeline_gross_rent_usd": sno.pipeline_gross_rent_usd,
            "disclosed_pipeline_rent_in_projects_usd": sno.pipeline_rent_in_projects_usd,
            "implied_rent_of_audited_boxes_usd": round(sum(r.annual_cash_base_rent_usd for r in rows), 2),
        },
        "assumptions": "Stage durations, free rent and carry cost are assumptions in config/sno_finance.yaml",
        "credit": CREDIT,
    }
    (paths.output / "wsr_ue_sno_summary.yaml").write_text(
        yaml.safe_dump(summary, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8"
    )
    return summary


async def _main(command: str, paths: Paths) -> None:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        http = PoliteClient(client)
        if command == "run-p1":
            from reit_sno.p1 import run_p1  # loaded only here, so P0 never depends on P1 code

            result = await run_p1(paths.root, http)
        else:
            result = await (discover(paths, http) if command == "phase0-discover" else run_p0(paths, http))
    print(yaml.safe_dump(result, sort_keys=False, allow_unicode=True, width=120))


def main() -> None:
    parser = argparse.ArgumentParser(prog="reit-sno")
    parser.add_argument("command", choices=["phase0-discover", "run-p0", "run-p1", "render"])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    paths = Paths(args.root)
    if args.command == "render":
        from reit_sno.plots import render

        print(render(paths.output / "wsr_ue_sno_audit_table.csv", paths.output / "sno_cash_rent_waterfall.png", CREDIT))
    else:
        asyncio.run(_main(args.command, paths))


if __name__ == "__main__":
    main()
