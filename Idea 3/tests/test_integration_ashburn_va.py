"""Mandatory end-to-end test: generic >= 25 MW campus parcel in Ashburn, Loudoun County, VA (Dominion GS-5).

The parcel is a synthetic rectangle at a generic coordinate; no real operator or building is represented.
Weather is a synthetic year shaped by approximate Dulles (IAD) monthly normals, so the test is fully offline.
"""

import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

from dataselection import spatial_funnel as sf
from dataselection.config import Assumptions, load_bess, load_tariff
from dataselection.diesel_env import assess_diesel_risk
from dataselection.finance_irr import underwrite
from dataselection.models import LowMidHighRange, UnderwritingResult, WarehouseCandidate
from dataselection.thermal_pue import build_profile

LAT, LON, CAMPUS_MW = 39.0437, -77.4875, 25.0
IAD_MONTHLY_MEAN_C = [0.8, 2.3, 6.9, 12.9, 17.8, 22.8, 25.3, 24.4, 20.4, 13.9, 8.2, 3.3]


def iad_like_year() -> tuple[np.ndarray, np.ndarray]:
    hours = np.arange(8760)
    mid_month = (np.arange(12) + 0.5) * 730
    base = np.interp(hours, mid_month, IAD_MONTHLY_MEAN_C, period=8760)
    swing = np.cos((hours % 24 - 15) / 24 * 2 * np.pi)
    return base + 5.5 * swing, 68.0 - 18.0 * swing


def run_ashburn() -> tuple[WarehouseCandidate, UnderwritingResult]:
    a, tariff, sources = Assumptions(), load_tariff("tariffs_dominion_gs5.yaml"), ["Synthetic Ashburn VA fixture"]
    to_utm = sf.projector(4326, 32618)
    c = to_utm(Point(LON, LAT))
    campus = box(c.x - 90, c.y - 65, c.x + 90, c.y + 65)

    ixp, ixp_km = sf.nearest_site(LAT, LON, [{"id": "ashburn-ix", "lat": 39.0165, "lon": -77.4600}])
    feeder = {"id": "GENERIC-34.5KV", "load_hc_mw": CAMPUS_MW, "geometry_utm": LineString([(c.x + 150, c.y - 500), (c.x + 150, c.y + 500)])}
    section, feeder_m = sf.FeederIndex([feeder]).nearest(campus, a.funnel["max_feeder_distance_m"])
    sqft = sf.footprint_sqft(campus)
    plumes = sf.prevailing_plume_bearings([315, 320, 180, 190], [8, 9, 5, 4])
    schools = sf.count_receptors(campus, LAT, LON, [{"name": "Generic school", "lat": 39.06, "lon": -77.50}], to_utm, plumes, 305, 35)

    t, rh = iad_like_year()
    thermal = build_profile("IAD-synthetic", t, rh, section["load_hc_mw"], a.uhi, a.curve, a.peak_percentile)
    diesel = assess_diesel_risk("VA DEQ", schools.radius, 0, 7.5, 9_000.0, sqft, 0.06, a.rules)
    site = WarehouseCandidate(
        structure_id="ASHBURN-GENERIC", lat=LAT, lon=LON, footprint_sqft=sqft, nearest_ixp_id=ixp["id"],
        ixp_distance_km=ixp_km, feeder_id=section["id"], load_hc_mw=section["load_hc_mw"], feeder_distance_m=feeder_m,
        ndsm_p95_m=11.0, roof_flatness_std_m=0.1, height_source_tier="USA_STRUCTURES_HEIGHT_FALLBACK",
        fema_flood_zone="X", seismic_pga_g=0.06, source_attribution=sources,
    )
    return site, underwrite(
        site.structure_id, site.load_hc_mw, sqft, thermal, diesel, tariff, load_bess(), a.finance,
        "2026-12-31T00:00:00Z", [*sources, tariff.source],
    )


def test_ashburn_campus_end_to_end():
    site, r = run_ashburn()
    assert site.ixp_distance_km < 5.0 and site.feeder_distance_m <= 300.0
    assert not sf.is_flood_excluded([site.fema_flood_zone], Assumptions().funnel["excluded_flood_zones"])
    assert r.tariff_id == "DOMINION_GS5_PRIMARY" and r.power_mw >= 25.0

    ranges = {k: v for k, v in vars(r).items() if isinstance(v, LowMidHighRange)}
    assert {"project_irr", "project_npv_usd", "bess_itc_usd", "total_capex_usd"} <= ranges.keys()
    assert all(v.low <= v.mid <= v.high for v in ranges.values())
    assert -1.0 <= r.project_irr.low and r.project_irr.high < 1.0  # decimals, never percent
    assert r.total_capex_usd.low > 1e8  # USD, not thousands or millions
    assert r.billable_it_mw.high < r.power_mw
    assert r.as_of_utc and r.generated_at_utc and len(r.source_attribution) == 2
    assert any("14-year" in w for w in r.warnings)


def test_gs5_never_reaches_a_warehouse():
    a, t = Assumptions(), iad_like_year()
    thermal = build_profile("IAD-synthetic", *t, 12.0, a.uhi, a.curve)
    diesel = assess_diesel_risk("VA DEQ", 0, 0, None, None, 80_000, 0.06, a.rules)
    with pytest.raises(ValueError, match="DOMINION_GS5"):
        underwrite("X", 12.0, 80_000, thermal, diesel, load_tariff("tariffs_dominion_gs5.yaml"), load_bess(), a.finance, "now", ["t"])
