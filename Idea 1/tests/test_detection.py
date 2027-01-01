"""Detection rates come from passes of 2021-2022 only, and company production never reaches the engine."""
import os
from pathlib import Path

import pandas as pd
import pytest
import yaml

from orbital_cli import detection, report_check
from orbital_core.env import load_env_file
from pyrosmelt.engine import EngineParams


def load(name):
    return yaml.safe_load(Path(f"config/{name}").read_text(encoding="utf-8"))


def passes(unit, hot, clear, calibrates=True, process="copper"):
    return pd.DataFrame({"unit_id": unit, "process": process, "calibrates": calibrates, "hot": [i < hot for i in range(clear)]})


def test_each_unit_has_one_vote_and_weak_units_have_none():
    table = pd.concat([passes("SUNNY", 80, 100), passes("CLOUDY", 10, 10), passes("TOO_FEW", 1, 5),
                       passes("ROOF", 0, 60), passes("UNPROVEN", 30, 60, calibrates=False)])
    units = detection.optical_rates(table, min_clear=10, min_rate=0.05).set_index("unit_id")
    assert units.votes.to_dict() == {"SUNNY": True, "CLOUDY": True, "TOO_FEW": False, "ROOF": False, "UNPROVEN": False}
    assert detection.class_rates(units.reset_index()) == {"copper": pytest.approx(0.9)}  # not 90/110


def test_so2_that_reads_the_same_when_stopped_has_no_vote():
    days = pd.DataFrame([("GOOD", "running", 0.6), ("GOOD", "running", 0.8), ("GOOD", "stopped", 0.1),
                         ("FOOLED", "running", 0.55), ("FOOLED", "stopped", 0.50)], columns=["site_id", "state", "reading"])
    sites, levels = detection.so2_levels(days, min_contrast=0.2)
    assert sites.votes.to_dict() == {"FOOLED": False, "GOOD": True}
    assert levels == {"running": pytest.approx(0.7), "stopped": pytest.approx(0.1)}


def test_baseline_stays_inside_2021_2022_and_names_a_source():
    for unit in load("a1_detection_baseline.yaml")["units"]:
        assert all(2021 <= span[edge].year <= 2022 for span in unit["running"] for edge in ("start", "end"))
        assert unit["source"] or not unit["calibrates"]


def test_longest_silence_by_hand():
    days = pd.date_range("2022-01-01", periods=12).date
    nights = pd.DataFrame({"unit_id": "A", "day": days, "satellites": [2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 2, 2],
                           "fire": [d in (0, 5) for d in range(12)], "period_start": [days[0]] * 9 + [days[9]] * 3})
    got = detection.longest_silences(nights, EngineParams(**load("engine_params.yaml"))).iloc[0]
    assert got.longest_silence == 3 and (got["from"], got["to"]) == (days[1], days[4])  # day 3 had one satellite and is skipped; periods do not join up
    assert got.fire_rate == pytest.approx(2 / 12) and not got.votes


def test_every_unit_uses_a_class_rate_never_its_own():
    rates = load("engine_params.yaml")["detection"]
    classes = {"steel_blast_furnace", "primary_copper_smelter"}
    assert set(rates) == classes | {"so2"}
    places = load("a1_global_atlas.yaml")["issuer_units"] + load("a1_ground_truth_events.yaml")["sites"]
    assert {p["process"] for p in places} <= classes
    assert not any({"p_det", "p_false"} & set(p) for p in places)


def test_company_production_is_read_by_the_report_check_only():
    """The firewall behind rule 1: the figures that judge the engine must not be able to steer it."""
    name = "a1_reported_production"
    readers = {p.name for p in Path("src").rglob("*.py") if name in p.read_text(encoding="utf-8")}
    assert readers == {"main.py"}
    main = Path("src/orbital_cli/main.py").read_text(encoding="utf-8")
    assert main.count(name) == 1
    line = next(row for row in main.splitlines() if name in row)
    assert "check_reports" in line or "check_reports" in main[main.index(name) - 400:main.index(name) + 400]
    reported = load("a1_reported_production.yaml")
    figures = {str(v) for years in reported["anode_kt"].values() for v in years.values()}
    figures |= {str(v) for block in ("company_smelted_t", "smelter_t") for q in reported["quarterly"][block].values() for v in q.values()}
    for config in ("engine_params.yaml", "a1_detection_baseline.yaml"):
        text = Path(f"config/{config}").read_text(encoding="utf-8")
        assert not any(figure in text for figure in figures)


def test_report_check_by_hand():
    days = pd.date_range("2023-01-01", "2024-12-31").date
    units = [{"issuer_ticker": "T", "unit_id": u, "nameplate_capacity_tpy": 365_250,
              "equity": [{"effective_from": pd.Timestamp("2000-01-01").date(), "equity_share": 0.5}]} for u in ("SEEN", "BLIND")]
    rows = [{"cohort": "issuer_unit", "site_id": u, "day": d, "low": 0.0, "high": 1.0, "sensors_used": "S2_SWIR" if u == "SEEN" else "",
             "mid": 0.5 if u == "BLIND" else {2023: 0.8, 2024: 0.6}[d.year]} for u in ("SEEN", "BLIND") for d in days]
    years = report_check.yearly_output(pd.DataFrame(rows), units, 365.25)
    table = report_check.compare(years, {"SEEN": {2023: 300.0, 2024: 400.0}, "BLIND": {2023: 200.0, 2024: 100.0}}).set_index(["unit_id", "year"])
    seen = table.loc[("SEEN", 2023)]
    assert (seen["mid"], seen.high, seen.always_on) == pytest.approx((292, 365, 365))  # 365 days x 1 kt x 0.8
    assert seen.error == pytest.approx(292 / 300 - 1) and seen.always_on_error == pytest.approx(365 / 300 - 1)
    assert bool(seen.inside_range) and not table.loc[("SEEN", 2024)].inside_range  # 400 is above full capacity
    assert table.loc[("SEEN", 2024)].same_direction == False  # noqa: E712  ours fell, the report rose
    assert table.loc["BLIND"].same_direction.isna().all()  # no reading, so no claim about direction
    totals = report_check.equity_totals(table.reset_index())
    assert totals.loc[("T", 2023), "reported"] == pytest.approx(250) and totals.loc[("T", 2023), "mid"] == pytest.approx((292 + 182.5) / 2)


def test_quarterly_check_by_hand():
    quarters = ["2025Q3", "2026Q2", "2026Q3"]
    index = pd.MultiIndex.from_product([["SEEN", "BLIND"], quarters])
    activity = pd.DataFrame({"low": 0.2, "mid": [0.5, 0.804, 0.8, 0.5, 0.5, 0.5], "high": 0.9, "readings": [9, 9, 9, 0, 0, 0], "full_t": 1000.0}, index=index)
    reported = {"quarters": ["2026Q3"], "flat_below": 0.01, "smelter_t": {"SEEN": {"2026Q3": 640.0}}, "company_plant": {"T": "SEEN"},
                "company_smelted_t": {"T": {"2025Q3": 100, "2026Q2": 130, "2026Q3": 110}},
                "states": {"SEEN": {"2026Q3": "running"}, "BLIND": {"2026Q3": "running"}}}
    table = report_check.compare_quarters(activity, reported)
    level = table[table.kind == "level"].iloc[0]
    assert (level.mid, level.error, level.always_on_error, level.agrees) == (800, pytest.approx(0.25), pytest.approx(0.5625), True)
    direction = table[table.kind == "direction"].set_index("against")
    assert direction.reported_change.to_dict() == {"year earlier": pytest.approx(0.1), "quarter earlier": pytest.approx(110 / 130 - 1)}
    assert direction.agrees.to_dict() == {"year earlier": True, "quarter earlier": None}  # we moved by 0.004 only: no call
    assert table[table.kind == "state"].set_index("unit_id").agrees.to_dict() == {"SEEN": True, "BLIND": None}


def test_reported_quarters_add_up_to_the_published_totals():
    smelted = load("a1_reported_production.yaml")["quarterly"]["company_smelted_t"]["SCCO"]
    last, now = ([smelted[f"{year}Q{n}"] for n in (1, 2, 3)] for year in (2025, 2026))
    assert sum(last) == 412_999 and sum(last[:2]) == 283_401 and sum(now[:2]) == 325_815
    change = lambda a, b: round(100 * (a / b - 1), 1)
    assert [change(now[1], last[1]), change(sum(now[:2]), sum(last[:2])), change(now[2], last[2]), change(sum(now), sum(last))] == [8.2, 15.0, 17.8, 15.8]


def test_env_file_fills_gaps_and_never_returns_a_value(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_TEST_A", "shell")
    monkeypatch.delenv("ORBITAL_TEST_B", raising=False)
    path = tmp_path / ".env"
    path.write_text('# note\nORBITAL_TEST_A=file\nORBITAL_TEST_B="secret"\nORBITAL_TEST_C=\n#ORBITAL_TEST_D=x\n', encoding="utf-8-sig")
    try:
        assert load_env_file(path) == ["ORBITAL_TEST_A", "ORBITAL_TEST_B"]
        assert (os.environ["ORBITAL_TEST_A"], os.environ["ORBITAL_TEST_B"]) == ("shell", "secret")
        assert "ORBITAL_TEST_C" not in os.environ and "ORBITAL_TEST_D" not in os.environ
    finally:
        os.environ.pop("ORBITAL_TEST_B", None)
    assert load_env_file(tmp_path / "missing") == []
