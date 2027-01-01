"""The output gate must pass on sound files and fail on each kind of damage."""
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
import yaml

from orbital_cli import detection, report_check
from orbital_cli import verify_gates as v
from orbital_cli.forecast import freeze_forecast
from orbital_core.models import EquityPeriod
from pyrosmelt import engine as e
from pyrosmelt.adapters.statutory_events import StatutoryEventsAdapter

UTC = timezone.utc
NOW = datetime(2026, 10, 5, tzinfo=UTC)
START, END = date(2023, 12, 25), date(2026, 9, 30)  # touches all three report years and the three quarters of 2026


def load(name):
    return yaml.safe_load(Path(f"config/{name}").read_text(encoding="utf-8"))


@pytest.fixture
def project(tmp_path, monkeypatch, sound_project):
    """A fresh copy for each test to damage."""
    for key in v.LIVE_KEYS:
        monkeypatch.delenv(key, raising=False)
    shutil.copytree(sound_project, tmp_path / "p")
    return tmp_path / "p"


@pytest.fixture(scope="module")
def sound_project(tmp_path_factory):
    """A small but complete project: real config and calibration passes, a few made-up satellite passes."""
    tmp_path = tmp_path_factory.mktemp("sound")
    shutil.copytree("config", tmp_path / "config")
    (tmp_path / "diagnostics").mkdir()
    for name in ("a1_detection_passes.csv", "a1_detection_so2_days.csv", "a1_silence_calibration.csv"):
        shutil.copy(f"diagnostics/{name}", tmp_path / "diagnostics" / name)
    (tmp_path / "src/pyrosmelt").mkdir(parents=True)
    shutil.copy("src/pyrosmelt/engine.py", tmp_path / "src/pyrosmelt")  # the forecast record notes its checksum
    out = tmp_path / "output"
    out.mkdir()
    config, atlas = load("engine_params.yaml"), load("a1_global_atlas.yaml")
    params, statutory = e.EngineParams(**config), StatutoryEventsAdapter(None, load("a1_statutory_events.yaml"))
    passes = [
        e.S2Pass(site_id="x", item_id="i", event_time_utc=datetime(2025, 7, d, 10, tzinfo=UTC), ring_clear_ratio=1.0, is_clear=True,
                 knowledge_time_utc=datetime(2025, 7, d, 16, tzinfo=UTC), source_attribution="t", heat_score=hot, hot_pixel_count=3 * hot)
        for d, hot in ((3, 1), (8, 0), (11, 1), (17, 1))
    ]
    days = [START + timedelta(days=i) for i in range((END - START).days + 1)]
    lit = [d for d in days if d.day % 3 == 0 and not date(2025, 3, 1) <= d <= date(2025, 4, 5)]  # Miami: no fire in March 2025
    fires = [e.ViirsNightDetection(site_id="x", event_time_utc=datetime(d.year, d.month, d.day, 9, tzinfo=UTC), frp_mw=5.0, distance_km=0.1,
                                   knowledge_time_utc=datetime(d.year, d.month, d.day, 12, tzinfo=UTC), source_attribution="t", satellite="N20") for d in lit]
    satellites = {d: 1 if d == date(2025, 3, 10) else 2 for d in days}
    pd.DataFrame(detection.night_rows({"cohort": "issuer_unit", "site_id": "FCX_MIAMI_AZ"}, START, END, fires, satellites, 1.5)).to_csv(
        tmp_path / "diagnostics/a1_silence_window.csv", index=False)
    rows, quarters = [], []
    for u in atlas["issuer_units"]:
        seen = [] if "GRESIK" in u["unit_id"] else passes  # one plant that no sensor can read, as in the real data
        at_miami = "MIAMI" in u["unit_id"]
        daily = e.run_daily_series(u["unit_id"], START, END, seen, fires if at_miami else [], {}, None, params, "t", u["process"],
                                   statutory.anchors(u["unit_id"], START, END), satellites if at_miami else None)
        rows += [{"cohort": "issuer_unit", **d.model_dump(exclude={"utilization", "warnings", "sensors_used"}), **d.utilization.model_dump(),
                  "sensors_used": "+".join(d.sensors_used)} for d in daily]
        schedule = [EquityPeriod(**p) for p in u["equity"]]
        quarters += [(u["product"], q) for q in e.aggregate_quarterly(daily, schedule, u["nameplate_capacity_tpy"], 365.25, u["issuer_ticker"])]
    pd.DataFrame(rows).to_parquet(out / "a1_daily_utilization.parquet")
    years = report_check.yearly_output(pd.DataFrame(rows), atlas["issuer_units"], 365.25)
    report_check.compare(years, load("a1_reported_production.yaml")["anode_kt"]).to_csv(tmp_path / "diagnostics/a1_report_check.csv", index=False)
    activity = report_check.quarterly_activity(pd.DataFrame(rows), atlas["issuer_units"], 365.25)
    report_check.compare_quarters(activity, load("a1_reported_production.yaml")["quarterly"]).to_csv(
        tmp_path / "diagnostics/a1_report_check_quarterly.csv", index=False)
    issuers: dict[str, list] = {}
    for q in e.rollup_issuers(quarters):
        issuers.setdefault(q.issuer_ticker, []).append(q.model_dump(mode="json"))
    (out / "a1_quarterly_signals.yaml").write_text(yaml.safe_dump({"issuers": issuers}), encoding="utf-8")
    stamps = {"event_time_utc": NOW, "knowledge_time_utc": NOW, "generated_at_utc": NOW, "source_attribution": "t"}
    pd.DataFrame([{"plant_id": p["plant_id"], "tier": "TIER_1_SWIR_CLEAR", "clear_sky_passes": 9, "tai_p90": 0.9, "b12_peak_p90": 0.9,
                   "heat_score_p90": 1.0, "hot_passes": 8, "nameplate_capacity_tpy": p["nameplate_capacity_tpy"], **stamps}
                  for p in atlas["plants"]]).to_csv(out / "a1_observability_matrix.csv", index=False)
    index = [{"check_type": "monthly_index", "month": f"2025-{m:02d}", "engine_inactive_share": 0.3, "savant_row_inactive_share": 0.2,
              "savant_global_inactive_share": 0.1, "article_check": "CONFIRMED", **stamps} for m in range(1, 13)]
    pd.DataFrame(index + [{"check_type": "named_plant", "month": "2025-01", **stamps}]).to_csv(out / "a1_savant_crosscheck.csv", index=False)
    freeze_forecast(tmp_path, "2025Q1", NOW)
    (out / "a1_ground_truth_curves.png").write_bytes(b"0" * 200_000)
    (tmp_path / "TASKS.md").write_text("- [!] BLOCKED Verify live keys (`AIRNOW_API_KEY`, `NASA_FIRMS_MAP_KEY`)\n", encoding="utf-8")
    return tmp_path


def failed(capsys):
    return {line.split()[1] for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")}


def test_sound_a1_output_passes_but_the_full_gate_still_needs_a2(project, capsys):
    assert v.verify_gates(project, "a1") == 0 and failed(capsys) == set()
    assert v.verify_gates(project) == 1
    assert failed(capsys) == {g.__name__ for g in v.A2_GATES}


def edit(path, change):
    is_csv = path.suffix == ".csv"
    table = change(pd.read_csv(path) if is_csv else pd.read_parquet(path))
    table.to_csv(path, index=False) if is_csv else table.to_parquet(path)


def freeze_variance(t):
    return t.assign(z_var=0.05)


def widen_box(t):
    return t.assign(high=(t.z_mean + 0.05).clip(0, 1))


def undo_anchor(t):
    return t.assign(z_mean=t.z_mean.where(~t.statutory_anchor_flag, 0.8))


def narrow_blind_plant(t):
    return t.assign(low=t.low.where(t.site_id != "FCX_GRESIK_PT_SMELTING", 0.4))


def call_cold_passes_half_hot(t):
    """What a filter would write that treats a cold pass as weak proof of half output."""
    day = t.sensors_used.eq("S2_SWIR") & t.day.astype(str).eq("2025-07-08")
    half = t.z_var.pow(0.5)
    z = t.z_mean.where(~day, 0.97)
    return t.assign(z_mean=z, low=(z - half).clip(0, 1), high=(z + half).clip(0, 1))


@pytest.mark.parametrize("name,change,gate", [
    ("a1_observability_matrix.csv", lambda t: t.iloc[1:], "atlas_keeps_every_plant"),
    ("a1_observability_matrix.csv", lambda t: t.assign(nameplate_capacity_tpy=None), "atlas_carries_capacity"),
    ("a1_daily_utilization.parquet", freeze_variance, "variance_is_propagated"),
    ("a1_daily_utilization.parquet", widen_box, "variance_is_propagated"),
    ("a1_daily_utilization.parquet", call_cold_passes_half_hot, "variance_is_propagated"),
    ("a1_daily_utilization.parquet", narrow_blind_plant, "blind_plants_keep_the_full_range"),
    ("a1_daily_utilization.parquet", lambda t: t.assign(mid=t.mid * 0.9), "reports_are_compared"),
    ("a1_daily_utilization.parquet", undo_anchor, "notices_pin_their_day"),
    ("a1_daily_utilization.parquet", lambda t: t.assign(mid=t.mid * 0.9), "tonnes_add_up"),
    ("a1_savant_crosscheck.csv", lambda t: t.assign(article_check="NOT_FOUND"), "savant_is_compared"),
    ("a1_savant_crosscheck.csv", lambda t: t.assign(engine_inactive_share=None), "savant_is_compared"),
])
def test_damaged_tables_fail_their_gate(project, capsys, name, change, gate):
    edit(project / "output" / name, change)
    assert v.verify_gates(project, "a1") == 1 and gate in failed(capsys)


@pytest.mark.parametrize("name,change", [
    ("a1_detection_passes.csv", lambda t: t.assign(event_time_utc=t.event_time_utc.str.replace("2021-", "2023-"))),  # not 2021-2022
    ("a1_detection_passes.csv", lambda t: t.assign(event_time_utc=t.event_time_utc.str.replace("2021-0", "2021-1", regex=False).where(t.unit_id == "SCC_ILO", t.event_time_utc))),
    ("a1_detection_passes.csv", lambda t: t.assign(hot=t.hot & (t.index % 3 > 0))),  # rates no longer match the config
    ("a1_detection_so2_days.csv", lambda t: t.assign(reading=t.reading * 0.8)),
])
def test_detection_rates_must_follow_from_the_stored_passes(project, capsys, name, change):
    edit(project / "diagnostics" / name, change)
    assert v.verify_gates(project, "a1") == 1 and failed(capsys) == {"detection_is_frozen_from_2021_2022"}


def first_silence_earlier(t):
    early = t.site_id.eq("FCX_MIAMI_AZ") & t.day.astype(str).eq("2025-03-12")
    return t.assign(sensors_used=t.sensors_used.where(~early, "VIIRS_SILENCE"))


def test_silence_readings_need_a_longer_silence_than_any_while_running(project, capsys):
    daily = pd.read_parquet(project / "output/a1_daily_utilization.parquet")
    silent = daily[daily.sensors_used.str.contains("SILENCE")]
    assert set(silent.site_id) == {"FCX_MIAMI_AZ"} and str(silent.day.min()) == "2025-03-16"  # 16th night; 10 March had one satellite
    edit(project / "output/a1_daily_utilization.parquet", first_silence_earlier)
    assert v.verify_gates(project, "a1") == 1 and "silence_is_frozen_and_rare" in failed(capsys)


@pytest.mark.parametrize("change", [
    lambda t: t.assign(day=t.day.str.replace("2022-", "2025-")),  # the year it is tested on
    lambda t: t.assign(fire=t.fire | t.day.eq("2022-07-10")),  # the longest silence is shorter than the config says
    lambda t: t.assign(satellites=1),
    lambda t: t.assign(unit_id="CLF_DEARBORN_BF"),  # shares its pixels with other equipment
])
def test_the_silence_limit_must_follow_from_the_stored_nights(project, capsys, change):
    edit(project / "diagnostics/a1_silence_calibration.csv", change)
    assert v.verify_gates(project, "a1") == 1 and failed(capsys) == {"silence_is_frozen_and_rare"}


@pytest.mark.parametrize("change", [lambda t: t[t.quarter != "2026Q3"], lambda t: t[t.kind != "level"], lambda t: t.assign(mid=t.mid * 0.9)])
def test_every_quarter_of_2026_must_be_compared_with_the_current_rows(project, capsys, change):
    edit(project / "diagnostics/a1_report_check_quarterly.csv", change)
    assert v.verify_gates(project, "a1") == 1 and failed(capsys) == {"reports_are_compared"}


def test_a_stored_forecast_can_be_written_once_and_never_changed(project, capsys):
    folder = project / "output/live_forecast/2025Q1"
    with pytest.raises(FileExistsError):
        freeze_forecast(project, "2025Q1", NOW)
    with pytest.raises(ValueError, match="not complete"):
        freeze_forecast(project, "2026Q4", NOW)
    record = yaml.safe_load((folder / "forecast.yaml").read_text(encoding="utf-8"))
    signals = yaml.safe_load((project / "output/a1_quarterly_signals.yaml").read_text(encoding="utf-8"))
    quarter = next(q for q in signals["issuers"]["FCX"] if q["quarter"] == "2025Q1")
    assert record["issuers"]["FCX"]["equity_production_tonnes"] == quarter["equity_production_tonnes"]
    assert record["units"]["FCX_GRESIK_PT_SMELTING"]["blind"] and not record["units"]["FCX_MIAMI_AZ"]["blind"]
    (folder / "forecast.yaml").write_bytes((folder / "forecast.yaml").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert v.verify_gates(project, "a1") == 0  # git may change line endings
    capsys.readouterr()
    edit(folder / "daily.csv", lambda t: t.assign(mid=t.mid * 1.01))
    assert v.verify_gates(project, "a1") == 1 and failed(capsys) == {"forecasts_are_untouched"}


def test_a_rate_changed_by_hand_fails(project, capsys):
    path = project / "config/engine_params.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("p_det: 0.901", "p_det: 0.766"), encoding="utf-8")
    assert v.verify_gates(project, "a1") == 1 and "detection_is_frozen_from_2021_2022" in failed(capsys)


def test_missing_tonnes_missing_files_and_false_ticks_fail(project, capsys):
    path = project / "output/a1_quarterly_signals.yaml"
    signals = yaml.safe_load(path.read_text(encoding="utf-8"))
    signals["issuers"]["SCCO"][0]["equity_production_tonnes"] = None
    path.write_text(yaml.safe_dump(signals), encoding="utf-8")
    (project / "output/a1_ground_truth_curves.png").rename(project / "elsewhere.png")
    (project / "TASKS.md").write_text("- [x] Verify live keys (`AIRNOW_API_KEY`, `NASA_FIRMS_MAP_KEY`)\n", encoding="utf-8")
    assert v.verify_gates(project, "a1") == 1
    assert failed(capsys) == {"tonnes_add_up", "chart_exists", "blockers_are_declared"}


def test_a_ticked_live_key_item_needs_fresh_readings_from_both_feeds(project, monkeypatch, capsys):
    for key in v.LIVE_KEYS:
        monkeypatch.setenv(key, "x")
    (project / "TASKS.md").write_text("- [x] Verify live keys (`AIRNOW_API_KEY`, `NASA_FIRMS_MAP_KEY`)\n", encoding="utf-8")
    path, now = project / "diagnostics/a1_live_feeds.csv", pd.Timestamp("2026-12-31T20:00Z")
    rows = [{"feed": f, "site_id": "S", "readings": 5, "last_utc": now - pd.Timedelta(hours=9), "generated_at_utc": now}
            for f in ("AIRNOW_SO2", "FIRMS_VIIRS_NIGHT")]
    assert v.verify_gates(project, "a1") == 1 and failed(capsys) == {"blockers_are_declared"}  # no file yet
    pd.DataFrame(rows).to_csv(path, index=False)
    assert v.verify_gates(project, "a1") == 0
    for damage in ({"readings": 0}, {"last_utc": now - pd.Timedelta(days=9)}):
        pd.DataFrame([rows[0], {**rows[1], **damage}]).to_csv(path, index=False)
        assert v.verify_gates(project, "a1") == 1
