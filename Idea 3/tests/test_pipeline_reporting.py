"""Offline run of the per-site pipeline steps, the memo, the CSV / YAML writers and the diagnostics blocks."""

import re

import pandas as pd
import pytest
import yaml
from shapely.geometry import box

from dataselection import cli
from dataselection import pipeline as pl
from dataselection import reporting as rp
from dataselection import spatial_funnel as sf
from dataselection.adapters.zoning_gis import UNKNOWN
from dataselection.adapters.zoning_memo_llm import CREDIT, recommendation, render_memo
from dataselection.config import Assumptions, load_bess, load_tariff, load_yaml
from dataselection.thermal_pue import build_profile

A, BESS, TARIFF = Assumptions(), load_bess(), load_tariff("tariffs_pge_b20.yaml")
TO_UTM = sf.projector(4326, 32610)
MONITOR = {"name": "Oakland", "year": 2024, "value": 6.1, "distance_m": 5000.0, "complete": True}


class Air:
    def nearest(self, pollutant, lat, lon):
        return MONITOR if pollutant == "pm25" else None


def site(schools=(), p50=9.0, review=None, sqft=45_000.0):
    wgs = box(-122.1005, 37.5995, -122.0995, 37.6000)
    utm = TO_UTM(wgs)
    b = {
        "structure_id": "USAS-1", "utm": utm, "lat": 37.59975, "lon": -122.1, "footprint_sqft": sqft, "occupancy": "Industrial/Light",
        "pga_g": 0.7, "power_mw": 10.0, "station": {"id": "HWD"}, "feeder_distance_m": 50.0, "ixp_km": 12.0,
        "ixp": {"id": "pdb-fac-1", "name": "Carrier hotel", "ix_count": 3, "net_count": 40}, "zones": [{"zone": "X", "subtype": "0.2 PCT"}],
        "section": {"feeder_id": "1", "feeder_name": "F 1", "section_load_mw": 12.0, "load_hc_mw": 10.0, "attributes": {"limiting_criteria": "Thermal"},
                    "feeder": {"load_mw": 12.0, "queued_load_mw": 2, "Substation": "S"}, "bank": {"load_mw": 10.0, "bank_id": "b1"}},
        "height": {"tier": "AWS_3DEP_EPT", "p95_m": 10.0, "p50_m": p50, "flatness_std_m": 0.2, "uncertainty_m": 0.3, "detail": "P"},
        "thermal": build_profile("HWD", [12.0, 20.0, 33.0], [80.0, 60.0, 30.0], 10.0, A.uhi, A.curve),
    }
    pl.evaluate(b, A, BESS, TARIFF, {"air_district": "BAAQMD"}, {"HWD": [90.0]}, list(schools), [], Air(), TO_UTM, "2026-12-31T00:00:00Z", 1, ["src"])
    return {
        "rank": 1, "site": pl.build_candidate(b, A.funnel).model_dump(), "thermal": b["thermal"].model_dump(), "diesel": b["diesel"].model_dump(),
        "underwriting": b["result"].model_dump(), "weather_source": "ASOS", "air_monitors": b["monitors"], "nearest_ixp": b["ixp"],
        "sensitivities": pl.sensitivities(b, TARIFF, BESS, A.finance, 1, 200.0), "review": review, "zoning": pl.attach_reading({"city": "Fremont", "district": "I-G", "share": 1.0, **UNKNOWN, "warnings": []}, None),
    }


def run(s):
    return {
        "utility": "pge_grip", "region": "East Bay", "generated_at_utc": "now", "sites": [s], "finance_assumptions": A.finance.model_dump(),
        "bess": BESS.model_dump(), "tariff_effective": TARIFF.effective_date, "assumption_sources": A.sources, "review_source": "NAIP",
        "funnel": [{"layer": "L1", "count": 23135, "note": "n"}], "height_tiers": {"AWS_3DEP_EPT": 3, "NO_HEIGHT_FROM_ANY_TIER": 1},
        "schema": {"url": "u", "layer_name": "LineDetail", "max_record_count": 2000, "load_field": "LoadCapacity_kW", "load_field_type": "int",
                   "fields": ["LoadCapacity_kW", "GenCapacity_kW"], "excluded_generation_fields": ["GenCapacity_kW"]},
    }


def test_flags_and_sensitivities():
    s = site()
    flags = {w.split(":")[0] for w in s["site"]["warnings"]}
    assert flags == {"QUEUED_LOAD", "PARTIAL_HIGH_BAY", "HIGH_DENSITY", "FLOOD_NOTE"}
    sens = {x["scenario"]: x["irr"] for x in s["sensitivities"]}
    assert sens["Base case"] == pytest.approx(s["underwriting"]["project_irr"]["mid"])
    assert all(v <= sens["Base case"] for v in sens.values()) and any("200 W per sq ft (9.0 MW)" in k for k in sens)
    assert s["underwriting"]["source_attribution"] == s["site"]["source_attribution"]


@pytest.mark.parametrize("sqft, flagged", [(40_101.0, True), (43_000.0, False), (118_000.0, True)])
def test_footprint_close_to_a_size_limit_is_flagged(sqft, flagged):
    assert any(w.startswith("FOOTPRINT_NEAR_LIMIT") for w in site(sqft=sqft)["site"]["warnings"]) is flagged


def test_school_next_door_reaches_the_memo():
    s = site(schools=[{"name": "A", "lat": 37.5998, "lon": -122.0980}])
    assert s["diesel"]["triggered_305m_buffer"] and s["site"]["downwind_school_count_305m"] == 1
    assert "**Triggered**: 1 K-12 school(s) within 305 m" in render_memo(run(s))


def test_memo_is_complete():
    text = render_memo(run(site()))
    for needle in ("## Recommendation", "Project IRR (decimal)", "## What moves the answer", "not reviewed", "System Impact Study", "LiDAR", CREDIT):
        assert needle in text
    # an unfilled value prints as None / nan; ordinary prose ("None of these are...") is fine
    assert not re.search(r"\bNone\b(?! of)|\bnan\b", text)


def test_lower_rank_memo_explains_itself_and_never_overwrites_the_top_site(tmp_path, monkeypatch):
    top = site(review={"building_type": "not_warehouse_likely", "note": "Office.", "date": "d"})
    second = site(review={"building_type": "warehouse", "note": "ok", "date": "d"})
    second["rank"], second["site"]["place"] = 2, "San Leandro, Alameda County"
    second["site"]["warnings"] = ["BANK_CAPACITY_UNVERIFIED: no substation-bank record."]
    third = site(review={"building_type": "warehouse", "note": "ok", "date": "d"})
    third["rank"], third["site"]["place"] = 3, "Fremont, Alameda County"
    r = run(top)
    r["sites"] = [top, second, third]
    assert "Why not the higher-ranked" not in render_memo(r)

    rp.write_outputs(r, tmp_path)
    before = (tmp_path / rp.MEMO_NAME).read_text(encoding="utf-8")
    monkeypatch.setattr(cli, "OUTPUT", tmp_path)
    cli.main(["render-memo", "--rank", "3"])
    text = (tmp_path / "ic_memo_rank3_fremont.md").read_text(encoding="utf-8")
    assert "aerial photos do not confirm it is a warehouse." in text and "no substation-bank record." in text
    assert (tmp_path / rp.MEMO_NAME).read_text(encoding="utf-8") == before


def test_recommendation_paths():
    uw = lambda lo, mid: {"project_npv_usd": {"low": lo, "mid": mid}, "project_irr": {"mid": 0.1}}  # noqa: E731
    assert recommendation(uw(-1, -1))[0] == "DO NOT ADVANCE"
    assert recommendation(uw(1, 2))[0] == "ADVANCE"
    assert recommendation(uw(-1, 2))[0].startswith("ADVANCE TO DILIGENCE")
    assert recommendation(uw(1, 2), {"building_type": "not_warehouse_likely", "note": "Office."})[0].startswith("HOLD")
    assert recommendation(uw(1, 2), {"building_type": "warehouse", "note": ""})[0] == "ADVANCE"


def test_outputs_and_diagnostics(tmp_path):
    r = run(site(review={"building_type": "warehouse", "note": "ok", "date": "d"}))
    csv, yml, memo = rp.write_outputs(r, tmp_path)
    row = pd.read_csv(csv).iloc[0]
    assert row["aerial_building_type"] == "warehouse" and row["project_irr_low"] <= row["project_irr_mid"] <= row["project_irr_high"]
    assert "HIGH_DENSITY" in row["warnings"] and "FEOC" in row["warnings"]  # site and finance flags both survive
    assert render_memo(yaml.safe_load(yml.read_text(encoding="utf-8"))) == memo.read_text(encoding="utf-8")

    diag = tmp_path / "D.md"
    diag.write_text("".join(f"<!-- AUTO:{n} -->\nold\n<!-- /AUTO:{n} -->\n" for n in ("funnel", "height", "schema_pge_grip")), encoding="utf-8")
    rp.update_diagnostics(diag, r)
    text = diag.read_text(encoding="utf-8")
    assert "old" not in text and "| L1 | 23,135 | n |" in text and "| `AWS_3DEP_EPT` | 3 | 0.750 |" in text
    with pytest.raises(ValueError):
        rp.replace_block(text, "missing", "")


async def test_store_and_unregioned_utility(tmp_path):
    store = pl.KeyedStore(tmp_path / "s.json")

    async def fetch():
        return 1.5

    assert await store.get("k", fetch) == 1.5
    store.save()
    assert pl.KeyedStore(tmp_path / "s.json").data == {"k": 1.5}
    with pytest.raises(SystemExit, match="no region"):
        await pl.run_vertical_slice("sce_drpep")


def test_reviews_never_carry_numbers_or_exclusions():
    for r in load_yaml("site_reviews.yaml")["reviews"].values():
        assert set(r) == {"date", "building_type", "note"}
