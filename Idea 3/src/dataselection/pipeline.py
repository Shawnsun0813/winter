"""Live vertical slice: Load ICA -> fiber -> buildings -> flood -> PUE -> air permit -> DCF -> 3DEP height -> Top 5."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from shapely import wkb

from dataselection import spatial_funnel as sf
from dataselection.adapters.census_geocoder import CensusPlaceAdapter
from dataselection.adapters.epa_air_receptors import AirDataAdapter, HifldHospitalAdapter, NcesSchoolAdapter
from dataselection.adapters.fiber_peering import PeeringDbAdapter
from dataselection.adapters.http import JsonCache, new_client
from dataselection.adapters.noaa_asos_landsat import AsosAdapter, OpenMeteoAdapter, station_weather
from dataselection.adapters.usa_structures import UsaStructuresAdapter
from dataselection.adapters.usgs_lidar_seismic import AwsEptAdapter, HeightResolver, NfhlAdapter, PlanetaryNdsmAdapter, SeismicAdapter
from dataselection.adapters.utility_ica import UtilityIcaAdapter
from dataselection.adapters.zoning_gis import ZoningGisAdapter
from dataselection.config import ROOT, Assumptions, load_bess, load_tariff, load_yaml
from dataselection.diesel_env import assess_diesel_risk
from dataselection.finance_irr import CASES, run_case, underwrite
from dataselection.models import LowMidHighRange, WarehouseCandidate, utc_now_iso
from dataselection.thermal_pue import build_profile

logger = logging.getLogger(__name__)
CACHE_DIR = ROOT / "data_cache"
WGS_PAD_DEG = 0.004  # just over 300 m, so buildings at the edge of the feeder envelope are kept


class KeyedStore:
    """One JSON file of per-building lookups, so a re-run does not re-download LiDAR."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    async def get(self, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
        if key not in self.data:
            self.data[key] = await fetch()
        return self.data[key]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data), encoding="utf-8")


async def _cached_geo(cache: JsonCache, key: str, fetch: Callable[[], Awaitable[list[dict]]]) -> list[dict]:
    async def dump() -> list[dict]:
        return [{**r, "geometry": r["geometry"].wkb_hex} for r in await fetch()]

    return [{**r, "geometry": wkb.loads(r["geometry"], hex=True)} for r in await cache.get(key, dump)]


async def _bounded(items: list, fn: Callable[[Any], Awaitable[Any]], limit: int) -> list:
    gate = asyncio.Semaphore(limit)

    async def one(item: Any) -> Any:
        async with gate:
            return await fn(item)

    return await asyncio.gather(*(one(i) for i in items))


def ica_adapter(client: Any, utility: str) -> UtilityIcaAdapter:
    cfg = load_yaml("utility_endpoints.yaml")
    return UtilityIcaAdapter(client, cfg["utilities"][utility], cfg["query"], cfg["forbidden_field_pattern"])


async def inspect_ica(utility: str) -> dict[str, Any]:
    async with new_client() as client:
        return await ica_adapter(client, utility).inspect()


def sensitivities(site: dict[str, Any], tariff: Any, bess: Any, fin: Any, start_month: int, density_flag: float) -> list[dict[str, Any]]:
    """Base-case IRR / NPV when one assumption moves. Deterministic re-runs of the same engine."""

    def shift(name: str, factor: float) -> Any:
        return fin.model_copy(update={name: getattr(fin, name).scaled(factor)})

    recovery = LowMidHighRange(low=0.80, mid=0.80, high=0.80)
    tests = [
        ("Base case", fin, 1.0),
        ("No terminal value (10-year cash flows only)", fin.model_copy(update={"include_terminal_value": False}), 1.0),
        ("Rent 15% lower", shift("rent_usd_per_kw_month", 0.85), 1.0),
        ("Conversion CapEx 15% higher", shift("conversion_capex_usd_per_mw_it", 1.15), 1.0),
        ("Only 80% of the power bill recovered from tenants", fin.model_copy(update={"power_cost_recovery_share": recovery}), 1.0),
        ("Utility confirms 25% less capacity", fin, 0.75),
    ]
    density = site["power_mw"] * 1e6 / site["footprint_sqft"]
    if density > density_flag:
        tests.append((f"Building holds only {density_flag:.0f} W per sq ft ({site['power_mw'] * density_flag / density:.1f} MW)", fin, density_flag / density))
    out = []
    for label, assumptions, mw_factor in tests:
        thermal = site["thermal"].model_copy(update={
            k: getattr(site["thermal"], k).scaled(mw_factor) for k in ("billable_it_mw_avg", "billable_it_mw_peak")
        })
        r = run_case(CASES[1], site["power_mw"] * mw_factor, site["footprint_sqft"], thermal, site["diesel"], tariff, bess, assumptions, start_month)
        out.append({"scenario": label, "irr": r.irr, "npv_usd": r.npv_usd})
    return out


async def run_vertical_slice(utility: str = "pge_grip", funnel_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg, a, bess, reviews = load_yaml("utility_endpoints.yaml"), Assumptions(), load_bess(), load_yaml("site_reviews.yaml")
    a.funnel.update(funnel_overrides or {})
    u, src, fn = cfg["utilities"][utility], cfg["sources"], a.funnel
    if "region" not in u:
        raise SystemExit(f"{utility} is configured for expansion but has no region yet; P0 runs pge_grip.")
    region, tariff = u["region"], load_tariff(u["tariff"])
    today = datetime.now(UTC).date()
    as_of, start_month = f"{today:%Y-%m-%d}T00:00:00Z", today.month % 12 + 1
    cache, log = JsonCache(CACHE_DIR), sf.FunnelLog()
    to_utm = sf.projector(4326, region["utm_epsg"])

    async with new_client() as client:
        # Layer 1: load capacity = min(line section, feeder, substation bank)
        ica = ica_adapter(client, utility)
        schema = await ica.inspect()
        pdb = PeeringDbAdapter(client, src["peeringdb"], cache)
        sections, core = await asyncio.gather(
            _cached_geo(cache, f"ica_{utility}_sections", lambda: ica.fetch_sections(region["bbox"], fn["min_load_hc_mw"])),
            pdb.core_facilities(),
        )
        feeder_ids = sorted({s["feeder_id"] for s in sections})
        log.record("Layer 1a: line sections `Load ICA >= 3.0 MW`", len(sections), f"{len(feeder_ids)} feeders, 3-phase only")
        feeders, banks = await asyncio.gather(
            cache.get(f"ica_{utility}_feeders", lambda: ica.fetch_limits("feeder_table", feeder_ids)),
            cache.get(f"ica_{utility}_banks", lambda: ica.fetch_limits("bank_table", feeder_ids)),
        )
        for s in sections:
            s["feeder"], s["bank"] = feeders.get(s["feeder_id"], {}), banks.get(s["feeder_id"], {})
            s["load_hc_mw"] = sf.effective_load_hc_mw(s["section_load_mw"], s["feeder"].get("load_mw"), s["bank"].get("load_mw"))
        sections = [s for s in sections if s["load_hc_mw"] >= fn["min_load_hc_mw"]]
        log.record("Layer 1b: still `>= 3.0 MW` after feeder and substation-bank limits", len(sections),
                   f"{len({s['feeder_id'] for s in sections})} feeders; wire capacity alone overstates what the bank can serve")

        # Layer 2: fiber
        mid = shapely.centroid(np.array([s["geometry"] for s in sections]))
        km = sf.min_distance_km(shapely.get_y(mid), shapely.get_x(mid), core)
        sections = [s for s, d in zip(sections, km, strict=True) if d <= fn["max_ixp_km"]]
        log.record("Layer 2: within `35 km` of a core IXP", len(sections),
                   f"{len({s['feeder_id'] for s in sections})} feeders; {len(core)} core facilities from cached `/api/fac`")
        for s, g in zip(sections, to_utm(np.array([s["geometry"] for s in sections])), strict=True):
            s["geometry_utm"] = g
        index = sf.FeederIndex(sections)

        # Layer 3a: buildings
        x0, y0, x1, y1 = shapely.total_bounds(np.array([s["geometry"] for s in sections]))
        envelope = [x0 - WGS_PAD_DEG, y0 - WGS_PAD_DEG, x1 + WGS_PAD_DEG, y1 + WGS_PAD_DEG]
        structures = UsaStructuresAdapter(client, src["usa_structures"], cfg["query"])
        raw = await _cached_geo(cache, f"usa_structures_{utility}", lambda: structures.fetch_buildings(envelope, fn["min_sqft"], fn["max_sqft"]))
        sized = []
        for b in raw:
            b["utm"] = to_utm(b["geometry"])
            b["footprint_sqft"] = sf.footprint_sqft(b["utm"])
            if sf.in_range(b["footprint_sqft"], fn["min_sqft"], fn["max_sqft"]):
                sized.append(b)
        log.record("Layer 3a-i: `USA Structures` `40,000-120,000 sq ft`", len(sized), "All uses, inside the feeder envelope")
        warehouses = [b for b in sized if b["is_warehouse_class"]]
        log.record("Layer 3a-ii: warehouse / industrial occupancy", len(warehouses), "Drops offices, retail, schools, labs, unclassified")
        near = []
        for b in warehouses:
            hit = index.nearest(b["utm"], fn["max_feeder_distance_m"])
            if hit is None:
                continue
            b["section"], b["feeder_distance_m"] = hit
            c = b["geometry"].centroid
            b["lat"], b["lon"] = c.y, c.x
            b["ixp"], b["ixp_km"] = sf.nearest_site(c.y, c.x, core)
            if b["ixp_km"] <= fn["max_ixp_km"]:
                near.append(b)
        log.record("Layer 3a-iii: within `300 m` of a qualifying feeder", len(near), "Nearest qualifying section, not the best one")

        # Layer 3c runs before 3b: the flood map is one bulk download, LiDAR is a read per building
        nfhl = NfhlAdapter(client, src["nfhl"])
        nfhl.index(await _cached_geo(cache, f"nfhl_{utility}", lambda: nfhl.fetch(envelope)))
        for b in near:
            b["zones"] = nfhl.zones(b["geometry"])
        unmapped = sum(not b["zones"] for b in near)
        dry = [b for b in near if b["zones"] and not sf.is_flood_excluded([z["zone"] for z in b["zones"]], fn["excluded_flood_zones"])]
        log.record("Layer 3c: outside `FEMA NFHL` 100-year flood zones", len(dry), f"Run before LiDAR; {unmapped} dropped because no flood zone could be verified")
        if not dry:
            raise SystemExit("no building survived the funnel")

        # Layers 4-5 and the DCF need no height, so every dry candidate is priced before any LiDAR is read
        seismic, pga_store = SeismicAdapter(client, src["usgs_seismic"]), KeyedStore(CACHE_DIR / "seismic_pga.json")
        air = AirDataAdapter(client, src["aqs"], CACHE_DIR)
        asos, meteo = AsosAdapter(client, src["asos"], CACHE_DIR), OpenMeteoAdapter(client, src["open_meteo"], src["asos"]["years"])
        stations = [{"id": k, "lat": v[0], "lon": v[1]} for k, v in region["asos_stations"].items()]
        for b in dry:
            b["station"] = sf.nearest_site(b["lat"], b["lon"], stations)[0]
            b["pga_key"] = f"{b['lat']:.2f},{b['lon']:.2f}"  # PGA is smooth at ~1 km
        used = {b["station"]["id"]: b["station"] for b in dry}
        end = today.replace(day=1)  # last full month

        async def pga(key: str) -> float:
            lat, lon = map(float, key.split(","))
            return await pga_store.get(key, lambda: seismic.pga_g(shapely.Point(lon, lat)))

        keys = sorted({b["pga_key"] for b in dry})
        try:
            schools, hospitals, _, pgas, *wx = await asyncio.gather(
                cache.get(f"schools_{utility}", lambda: NcesSchoolAdapter(client, src["nces_public"], src["nces_private"]).points(envelope)),
                cache.get(f"hospitals_{utility}", lambda: HifldHospitalAdapter(client, src["hifld_hospitals"]).points(envelope)),
                air.load(),
                _bounded(keys, pga, 6),
                *(station_weather(asos, meteo, s["id"], s["lat"], s["lon"], end) for s in used.values()),
            )
        finally:
            pga_store.save()
        pga_by_key, weather = dict(zip(keys, pgas, strict=True)), dict(zip(used, wx, strict=True))
        plumes = {k: sf.prevailing_plume_bearings(w["wind_from_deg"], w["wind_speed"]) for k, (w, _) in weather.items()}
        profiles: dict[tuple[str, float], Any] = {}  # buildings on one bank share the same station and megawatts
        for b in dry:
            b["pga_g"], b["power_mw"] = pga_by_key[b["pga_key"]], min(b["section"]["load_hc_mw"], fn["max_site_mw"])
            key = (b["station"]["id"], b["power_mw"])
            if key not in profiles:
                df = weather[key[0]][0]
                profiles[key] = build_profile(key[0], df["t_db_c"], df["rh_pct"], key[1], a.uhi, a.curve, a.peak_percentile)
            b["thermal"] = profiles[key]
            evaluate(b, a, bess, tariff, u, plumes, schools, hospitals, air, to_utm, as_of, start_month, sources_for(b, ica.source, weather, tariff))
        flagged = sum(b["diesel"].triggered_305m_buffer for b in dry)
        log.record("Layer 5: `BAAQMD 305 m` school / hospital / PM2.5 flagged", flagged, "Kept in the ranking with +12-18 months and Tier-4 CapEx")

        # Layer 3b: tiered roof height, best-ranked first. Height is pass/fail and never changes NPV order.
        ranked = sorted(dry, key=lambda b: (-b["result"].project_npv_usd.mid, b["structure_id"]))
        shortlist, gate = ranked[: fn["max_lidar_candidates"]], fn["height_gate_statistic"]
        rules = src["height_rules"]
        hag = PlanetaryNdsmAdapter(client, src["planetary_computer"], rules)
        await hag.load_items(region["bbox"])
        ept = AwsEptAdapter(client, src["aws_ept"], rules, region["ept_projects"], region["utm_epsg"])
        resolver, height_store = HeightResolver(hag, ept), KeyedStore(CACHE_DIR / "roof_heights.json")

        async def height(b: dict) -> None:
            b["height"] = await height_store.get(b["structure_id"], lambda: resolver.resolve(b["geometry"], b["height_attr_m"]))

        log.record("Shortlist sent to 3DEP LiDAR", len(shortlist), f"Best {len(shortlist)} of {len(dry)} by base-case NPV")
        try:
            await _bounded(shortlist, height, 8)
        finally:
            height_store.save()
        tiers = Counter(b["height"]["tier"] if b["height"] else "NO_HEIGHT_FROM_ANY_TIER" for b in shortlist)
        tall = [b for b in shortlist if b["height"] and sf.passes_height(b["height"][gate], fn["min_ndsm_m"])]
        log.record(f"Layer 3b: `3DEP nDSM {gate[:3]} >= {fn['min_ndsm_m']} m`", len(tall), f"{sum(b['height']['p50_m'] >= fn['min_ndsm_m'] for b in tall)} of these also have a MEDIAN roof height at or above it")

        top = sf.select_top_n(tall, fn["top_n"], fn["max_sites_per_feeder"], fn["max_sites_per_bank"])
        if not top:
            raise SystemExit("no building survived the funnel")
        log.record("Ranked Top 5", len(top), "By base-case NPV; at most one site per feeder and per substation bank")
        for b in top:
            b["candidate"] = build_candidate(b, fn)
        census = CensusPlaceAdapter(client, src["census_geocoder"])
        places = await _bounded(top, lambda b: census.place(b["lat"], b["lon"]), 3)
        zoning = ZoningGisAdapter(client, load_yaml("zoning.yaml")["cities"])  # P1: flags only
        for b, place in zip(top, places, strict=True):
            found = await zoning.check(place, b["geometry"])
            b["zoning"] = attach_reading(found, load_reading(found, CACHE_DIR / "zoning"))
        for b in top:
            b["ixp"] = {**b["ixp"], "net_count": await pdb.network_count(b["ixp"]["fac_id"])}

    sites = []
    for rank, (b, place) in enumerate(zip(top, places, strict=True), 1):
        b["candidate"].place = place
        sites.append({
            "rank": rank, "site": b["candidate"].model_dump(), "thermal": b["thermal"].model_dump(), "diesel": b["diesel"].model_dump(),
            "underwriting": b["result"].model_dump(), "weather_source": weather[b["station"]["id"]][1],
            "air_monitors": b["monitors"], "plume_bearings_deg": plumes[b["station"]["id"]],
            "nearest_ixp": b["ixp"], "sensitivities": sensitivities(b, tariff, bess, a.finance, start_month, fn["density_flag_w_per_sqft"]),
            "review": reviews["reviews"].get(b["structure_id"]), "zoning": b["zoning"],
        })
    return {
        "utility": utility, "region": region["name"], "as_of_utc": as_of, "generated_at_utc": utc_now_iso(), "schema": schema,
        "funnel": [{"layer": n, "count": c, "note": t} for n, c, t in log.steps], "height_tiers": dict(tiers),
        "review_source": reviews["source"], "tariff_source": tariff.source, "tariff_effective": tariff.effective_date,
        "assumption_sources": a.sources, "finance_assumptions": a.finance.model_dump(), "bess": bess.model_dump(), "sites": sites,
    }


def reading_path(folder: Path, city: str, district: str) -> Path:
    return folder / f"{city}_{district}.json".lower().replace(" ", "_")


def load_reading(zoning: dict[str, Any], folder: Path) -> dict[str, Any] | None:
    """A saved `read-zoning` result for this district, if there is one."""
    path = reading_path(folder, zoning["city"], zoning["district"])
    return json.loads(path.read_text(encoding="utf-8")) if zoning["district"] and path.exists() else None


def attach_reading(zoning: dict[str, Any], reading: dict[str, Any] | None) -> dict[str, Any]:
    """Add the PDF reading and compare it with the hand-checked rule. A mismatch is flagged, never resolved silently."""
    out = {**zoning, "reading": reading, "warnings": list(zoning["warnings"])}
    if reading and reading["status"] not in ("unknown", zoning["status"]):
        out["warnings"].append(f"ZONING_DISAGREEMENT: the PDF reading says '{reading['status']}', the rule table says '{zoning['status']}'. A person must check the code.")
    return out


def sources_for(b: dict, ica_source: str, weather: dict, tariff: Any) -> list[str]:
    return [
        ica_source, PeeringDbAdapter.source, UsaStructuresAdapter.source, NfhlAdapter.source, SeismicAdapter.source,
        weather[b["station"]["id"]][1], AirDataAdapter.source, NcesSchoolAdapter.source, HifldHospitalAdapter.source, tariff.source,
    ]


def evaluate(
    b: dict, a: Assumptions, bess: Any, tariff: Any, u: dict, plumes: dict, schools: list, hospitals: list,
    air: AirDataAdapter, to_utm: Callable, as_of: str, start_month: int, sources: list[str],
) -> None:
    """Air-permit screen and DCF for one building. Needs ``thermal``, ``pga_g`` and ``power_mw`` already attached."""
    fn, sec = a.funnel, b["section"]
    geo = (b["utm"], b["lat"], b["lon"])
    cone = (to_utm, plumes[b["station"]["id"]], fn["receptor_radius_m"], fn["downwind_half_angle_deg"])
    b["schools"], b["hospitals"] = sf.count_receptors(*geo, schools, *cone), sf.count_receptors(*geo, hospitals, *cone)
    pm25, no2 = air.nearest("pm25", b["lat"], b["lon"]), air.nearest("no2", b["lat"], b["lon"])
    b["monitors"], b["sources"] = {"pm25": pm25, "no2": no2}, sources
    b["feeder_id"], b["bank_id"] = sec["feeder_id"], str(sec["bank"].get("bank_id") or "")
    b["substation"] = str(sec["feeder"].get("Substation") or "")
    b["diesel"] = assess_diesel_risk(
        u["air_district"], b["schools"].radius, b["hospitals"].radius, pm25 and pm25["value"], pm25 and pm25["distance_m"],
        b["footprint_sqft"], b["pga_g"], a.rules,
    )
    b["result"] = underwrite(
        b["structure_id"], b["power_mw"], b["footprint_sqft"], b["thermal"], b["diesel"], tariff, bess, a.finance, as_of, sources, start_month
    )


def build_candidate(b: dict, fn: dict[str, Any]) -> WarehouseCandidate:
    """Final record for a Top-N site, including every flag a reviewer should see."""
    sec, h, zones, pm25 = b["section"], b["height"], b["zones"], b["monitors"]["pm25"]
    queued = sec["feeder"].get("queued_load_mw")
    warnings = []
    if sec["bank"].get("load_mw") is None:
        warnings.append("BANK_CAPACITY_UNVERIFIED: no substation-bank record, so capacity rests on wire and feeder values only.")
    if queued:
        warnings.append(f"QUEUED_LOAD: {queued} MW of other load is already queued on this feeder.")
    if h["p50_m"] < fn["min_ndsm_m"]:
        warnings.append(f"PARTIAL_HIGH_BAY: the median roof height is {h['p50_m']:.1f} m; only part of the roof reaches {fn['min_ndsm_m']} m.")
    near_limit = [v for v in (fn["min_sqft"], fn["max_sqft"]) if abs(b["footprint_sqft"] - v) <= fn["footprint_tolerance"] * v]
    if near_limit:
        warnings.append(f"FOOTPRINT_NEAR_LIMIT: {b['footprint_sqft']:,.0f} sq ft is within {fn['footprint_tolerance']:.2f} (decimal share) of the {near_limit[0]:,.0f} sq ft limit, which is inside the mapping error; survey the real floor area.")
    density = b["power_mw"] * 1e6 / b["footprint_sqft"]
    if density > fn["density_flag_w_per_sqft"]:
        warnings.append(f"HIGH_DENSITY: {density:.0f} W per sq ft of footprint is above the {fn['density_flag_w_per_sqft']:.0f} W review level; the building may not hold this many megawatts.")
    if h["tier"] == "USA_STRUCTURES_HEIGHT_FALLBACK":
        warnings.append("HEIGHT_FALLBACK: height comes from a published attribute, not LiDAR; roof flatness is unknown.")
    for z in sorted({z["subtype"] for z in zones if z["subtype"] and "MINIMAL" not in z["subtype"]}):
        warnings.append(f"FLOOD_NOTE: footprint touches '{z}'.")
    if pm25 is None or not pm25["complete"]:
        warnings.append("PM25_BACKGROUND_WEAK: no complete-year PM2.5 monitor in range.")
    height_source = {"PC_3DEP_HAG_COG": PlanetaryNdsmAdapter.source, "AWS_3DEP_EPT": AwsEptAdapter.source}.get(h["tier"])
    b["result"].source_attribution = [*b["sources"], *filter(None, [height_source]), CensusPlaceAdapter.source]
    return WarehouseCandidate(
        structure_id=b["structure_id"], lat=round(b["lat"], 6), lon=round(b["lon"], 6), footprint_sqft=round(b["footprint_sqft"], 0),
        nearest_ixp_id=b["ixp"]["id"], nearest_ixp_name=b["ixp"]["name"], ixp_distance_km=round(b["ixp_km"], 2),
        feeder_id=sec["feeder_id"], feeder_name=sec["feeder_name"], load_hc_mw=sec["load_hc_mw"], feeder_distance_m=round(b["feeder_distance_m"], 1),
        section_load_mw=sec["section_load_mw"], feeder_load_mw=sec["feeder"].get("load_mw"), bank_load_mw=sec["bank"].get("load_mw"),
        bank_id=b["bank_id"], queued_load_mw=queued,
        lica_analysis_date=str(sec["attributes"].get("lica_analysis_date") or ""), limiting_criteria=str(sec["attributes"].get("limiting_criteria") or ""),
        ndsm_p95_m=round(h["p95_m"], 2), ndsm_p50_m=round(h["p50_m"], 2), roof_flatness_std_m=round(h["flatness_std_m"], 3),
        height_source_tier=h["tier"], height_uncertainty_m=h["uncertainty_m"], height_source_detail=h["detail"],
        fema_flood_zone="/".join(sorted({z["zone"] for z in zones})), seismic_pga_g=b["pga_g"], occupancy=b["occupancy"],
        downwind_school_count_305m=b["schools"].downwind, downwind_hospital_count_305m=b["hospitals"].downwind,
        radius_school_count_305m=b["schools"].radius, radius_hospital_count_305m=b["hospitals"].radius,
        warnings=warnings, source_attribution=b["result"].source_attribution,
    )
