"""Engine maths, checked against hand-computed values."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
import yaml

from orbital_core.models import EquityPeriod, LowMidHighRange
from pyrosmelt import engine as e

PARAMS = e.EngineParams(**yaml.safe_load(Path("config/engine_params.yaml").read_text(encoding="utf-8")))
UTC = timezone.utc
SRC = "unit-test"


def at(*args):
    return datetime(*args, tzinfo=UTC)


def s2(when, tai=0.5, b12=0.6, score=1.0, clear=True, latency_h=6):
    return e.S2Pass(site_id="X", event_time_utc=when, knowledge_time_utc=when + timedelta(hours=latency_h),
                    source_attribution=SRC, item_id="i", ring_clear_ratio=1.0 if clear else 0.1, is_clear=clear,
                    tai_max=tai if clear else None, b12_peak=b12 if clear else None, heat_score=score if clear else None)


# ---- reflectance and heat --------------------------------------------------
def test_offset_is_subtracted_exactly_once():
    dn = np.array([1500, 500])
    r = PARAMS.sentinel2
    assert e.to_reflectance(dn, 5.13, True, r).tolist() == pytest.approx([0.15, 0.05])
    assert e.to_reflectance(dn, 5.13, False, r).tolist() == pytest.approx([0.05, 0.0])  # clipped
    assert e.to_reflectance(dn, 3.01, False, r).tolist() == pytest.approx([0.15, 0.05])


def test_ring_ratio_ignores_core():
    scl = np.full((3, 3), 9)
    scl[0, :] = [4, 5, 6]
    ring = np.zeros((3, 3), bool)
    ring[:2, :] = True
    assert e.ring_clear_ratio(scl, ring, PARAMS.sentinel2) == 0.5
    assert e.ring_clear_ratio(scl, np.zeros((3, 3), bool), PARAMS.sentinel2) == 0.0


def scene(b12, b11, b8a, ring=0.12):
    """One row of core pixels with a row of quiet ring pixels under it."""
    n = len(b12)
    core = np.vstack([np.ones(n, bool), np.zeros(n, bool)])
    stack = lambda band, quiet: np.vstack([np.array(band, float), np.full(n, quiet)])
    return stack(b12, ring), stack(b11, 0.12), stack(b8a, 0.10), core, ~core, PARAMS.optical


def test_core_heat_finds_the_furnace_and_skips_dark_noise():
    got = e.compute_core_heat(*scene([0.90, 0.03, 0.20], [0.30, 0.02, 0.25], [0.10, 0.005, 0.20]))
    assert got["tai_max"] == pytest.approx(0.8)
    assert got["b12_peak"] == 0.90 and got["b11_at_peak"] == 0.30 and got["hot_pixel_count"] == 1
    assert got["heat_score"] == 1.0 and got["ring_b12_background"] == pytest.approx(0.12)
    assert got["nhi_swir_at_best"] == pytest.approx(0.5) and got["delta_b12_at_best"] == pytest.approx(0.78)
    # Idle furnace: a dim pixel with high TAI beside a bright cold roof must not add up to "running".
    idle = e.compute_core_heat(*scene([0.18, 0.60], [0.05, 0.70], [0.06, 0.60]))
    assert idle["tai_max"] == pytest.approx(0.5) and idle["b12_peak"] == 0.60 and idle["heat_score"] == 0.0
    dark = e.compute_core_heat(*scene([0.04, 0.05], [0.01, 0.01], [0.01, 0.01]))
    assert dark["tai_max"] == 0.0 and dark["heat_score"] == 0.0 and dark["hot_pixel_count"] == 0


def test_core_heat_without_core_or_ring_pixels_gives_no_reading():
    b12, b11, b8a, core, ring, p = scene([0.9], [0.3], [0.1])
    nothing = np.zeros_like(core)
    assert e.compute_core_heat(b12, b11, b8a, nothing, ring, p)["heat_score"] is None
    no_ring = e.compute_core_heat(b12, b11, b8a, core, nothing, p)
    assert no_ring["heat_score"] is None and no_ring["ring_b12_background"] is None


def test_sunlit_desert_scores_zero():
    """Bright, flat 1.6 to 2.2 um spectrum, TAI well above tai_on: the old rule called this a furnace."""
    slag = scene([0.50, 0.48], [0.49, 0.48], [0.20, 0.20], ring=0.45)
    got = e.compute_core_heat(*slag)
    assert got["tai_max"] > PARAMS.optical.tai_on and got["b12_peak"] > PARAMS.optical.b12_peak_min
    assert got["heat_score"] == 0.0 and got["hot_pixel_count"] == 0


@pytest.mark.parametrize("tai,b12,expected", [(0.08, 1.0, 0.0), (0.20, 1.0, 0.5), (0.32, 0.35, 1.0), (0.9, 0.275, 0.5), (0.9, 0.2, 0.0), (-1, 1, 0)])
def test_optical_score(tai, b12, expected):
    assert e.optical_firing_score(tai, b12, 0.5, 0.5, PARAMS.optical) == pytest.approx(expected)


@pytest.mark.parametrize("nhi,delta,expected", [(0.5, 0.5, 1.0), (0.05, 0.5, 0.0), (0.5, 0.02, 0.0), (-0.1, -0.1, 0.0)])
def test_both_physical_gates_are_required(nhi, delta, expected):
    assert e.optical_firing_score(0.9, 1.0, nhi, delta, PARAMS.optical) == expected


# ---- point-in-time ---------------------------------------------------------
def test_americas_afternoon_pass_survives_midnight():
    late = s2(at(2026, 12, 12, 18, 30))  # known 00:30 UTC next day
    assert e.latest_fresh([late], date(2026, 12, 12), 1) is None
    assert e.latest_fresh([late], date(2026, 12, 13), 1) is late
    assert e.latest_fresh([late], date(2026, 12, 14), 1) is None


def test_latest_fresh_takes_newest_and_skips_invalid():
    a, b = s2(at(2026, 1, 1, 10)), s2(at(2026, 1, 2, 10))
    bad = s2(at(2026, 1, 2, 11)).model_copy(update={"is_valid": False})
    assert e.latest_fresh([a, b, bad], date(2026, 1, 2), 1) is b


# ---- SO2 -------------------------------------------------------------------
def so2(when, value, archival=False, latency=timedelta(hours=3), valid=True):
    return e.So2Hour(site_id="X", event_time_utc=when, knowledge_time_utc=when + latency, source_attribution=SRC,
                     station_id="s", value=value, unit="ppb", is_archival_lagged=archival, is_valid=valid)


def wind(when, frm, speed=3.0):
    return e.WindHour(site_id="X", event_time_utc=when, knowledge_time_utc=when, source_attribution=SRC,
                      station_id="w", wind_speed_ms=speed, wind_from_deg=frm)


def test_so2_gate_keeps_only_daytime_windy_downwind_hours():
    day = date(2026, 6, 10)
    rows = [  # (hour, wind from, speed, value); monitor is due east, lon 0
        (9, 270, 3, 10), (10, 280, 3, 12), (11, 250, 3, 14), (12, 270, 3, 16),  # downwind
        (13, 90, 3, 2), (14, 100, 3, 4),  # upwind background
        (15, 0, 3, 99),  # crosswind: neither
        (16, 270, 1.0, 99),  # calm
        (3, 270, 3, 99),  # night
    ]
    hours = [so2(at(2026, 6, 10, h), v) for h, _, _, v in rows]
    winds = {at(2026, 6, 10, h): wind(at(2026, 6, 10, h), f, s) for h, f, s, _ in rows}
    hours.append(so2(at(2026, 6, 10, 8), 99))  # no wind record
    hours.append(so2(at(2026, 6, 1, 12), 99))  # outside the trailing week
    hours.append(so2(at(2026, 6, 10, 12), 99, valid=False))
    sig = e.compute_so2_signal(hours, winds, 90.0, 0.0, day, PARAMS.so2)
    assert (sig.downwind_hours, sig.background_hours) == (4, 2)
    assert sig.delta == pytest.approx(13 - 3) and sig.pit_safe
    assert e.compute_so2_signal(hours[1:], winds, 90.0, 0.0, day, PARAMS.so2).delta is None


def test_archival_so2_is_used_but_flagged_not_point_in_time():
    day = date(2026, 6, 10)
    lag = timedelta(days=120)
    winds = {at(2026, 6, 10, h): wind(at(2026, 6, 10, h), 270 if h < 13 else 90) for h in range(9, 15)}
    archival = [so2(at(2026, 6, 10, h), 5, archival=True, latency=lag) for h in range(9, 15)]
    sig = e.compute_so2_signal(archival, winds, 90.0, 0.0, day, PARAMS.so2)
    assert sig.delta == 0 and not sig.pit_safe
    late = [so2(at(2026, 6, 10, h), 5, latency=lag) for h in range(9, 15)]
    assert e.compute_so2_signal(late, winds, 90.0, 0.0, day, PARAMS.so2).downwind_hours == 0


def test_reference_delta_and_score():
    sig = lambda d: e.So2WeekSignal(downwind_hours=5, background_hours=5, delta=d, pit_safe=True)
    assert e.reference_delta([sig(2.0), sig(4.0), sig(None)], PARAMS.so2) == 3.0
    assert e.reference_delta([sig(0.2)], PARAMS.so2) is None
    assert e.reference_delta([], PARAMS.so2) is None
    assert e.so2_firing_score(1.5, 3.0) == 0.5 and e.so2_firing_score(-1, 3.0) == 0.0


# ---- state-space -----------------------------------------------------------
PREV = LowMidHighRange(low=0.4, mid=0.6, high=0.8)


@pytest.mark.parametrize(
    "score,viirs,so2_score,expected,operator",
    [
        (0.5, True, 0.0, (0.45, 0.5, 0.55), "S2_SWIR"),
        (0.0, False, None, (0.0, 0.0, 0.05), "S2_SWIR"),
        (None, True, 0.0, (0.70, 0.85, 1.0), "VIIRS_NIGHT"),
        (None, False, 0.0, (0.30, 0.45, 0.60), "SO2_DOWNWIND"),
        (None, False, None, (0.34, 0.60, 0.84), "HOLD"),
    ],
)
def test_sensor_priority(score, viirs, so2_score, expected, operator):
    state, op = e.step_state(PREV, score, viirs, so2_score, PARAMS.state_space)
    assert op == operator
    assert (state.low, state.mid, state.high) == pytest.approx(expected)


def test_cloud_gap_is_a_martingale():
    """A cold furnace must still read cold after a month of cloud. Only the range may widen."""
    state = LowMidHighRange(low=0.0, mid=0.02, high=0.07)
    highs = []
    for _ in range(30):
        state, _op = e.step_state(state, None, False, None, PARAMS.state_space)
        highs.append(state.high)
        assert state.mid == 0.02
    assert highs == sorted(highs) and highs[-1] == 1.0 and state.low == 0.0


def test_daily_series_and_quarterly_equity_switch():
    start, end = date(2024, 6, 27), date(2024, 7, 2)
    passes = [s2(at(2024, 6, 27, 10)), s2(at(2024, 6, 28, 10), clear=False)]
    fire = e.ViirsNightDetection(site_id="X", event_time_utc=at(2024, 6, 30, 1), knowledge_time_utc=at(2024, 6, 30, 4),
                                 source_attribution=SRC, frp_mw=2.0, distance_km=0.2, satellite="N20")
    weak = fire.model_copy(update={"frp_mw": 0.5, "event_time_utc": at(2024, 7, 2, 1)})
    signals = {date(2024, 7, 2): e.So2WeekSignal(downwind_hours=5, background_hours=5, delta=2.0, pit_safe=False)}
    daily = e.run_daily_series("X", start, end, passes, [fire, weak], signals, 4.0, PARAMS, SRC)
    assert [d.operator for d in daily] == ["S2_SWIR", "S2_SWIR", "HOLD", "VIIRS_NIGHT", "VIIRS_NIGHT", "SO2_DOWNWIND"]
    assert [d.pit_safe for d in daily] == [True] * 5 + [False]
    schedule = [
        EquityPeriod(effective_from=date(2000, 1, 1), effective_to=date(2024, 6, 29), equity_share=0.1926),
        EquityPeriod(effective_from=date(2024, 6, 30), equity_share=0.3218),
    ]
    q2, q3 = e.aggregate_quarterly(daily, schedule)
    assert (q2.quarter, q2.days, q3.quarter, q3.days) == ("2024Q2", 4, "2024Q3", 2)
    mids = [d.utilization.mid for d in daily]
    assert q2.equity_weighted_utilization.mid == pytest.approx((sum(mids[:3]) * 0.1926 + mids[3] * 0.3218) / 4)
    assert q3.equity_weighted_utilization.mid == pytest.approx(q3.utilization.mid * 0.3218)
    assert q2.pit_safe and not q3.pit_safe
    # Without a usable reference, SO2 is ignored rather than guessed.
    assert e.run_daily_series("X", end, end, [], [], signals, None, PARAMS, SRC)[0].operator == "HOLD"


# ---- unit separation --------------------------------------------------------
def test_compare_units_counts_agreement_on_shared_clear_passes():
    def unit(scores):
        return [s2(at(2026, 1, i + 1, 16), score=v or 0.0, clear=v is not None).model_copy(
            update={"hot_pixel_count": int(bool(v == 1.0))}) for i, v in enumerate(scores)]

    got = e.compare_units(unit([1.0, 1.0, 0.0, 0.0, None]), unit([1.0, 0.0, 1.0, 0.0, 1.0]))
    assert (got.shared_passes, got.both_hot, got.only_first, got.only_second, got.neither) == (4, 1, 1, 1, 1)
    assert got.score_correlation == pytest.approx(0.0)
    assert e.compare_units(unit([1.0]), unit([1.0])).score_correlation is None


# ---- tiers -----------------------------------------------------------------
@pytest.mark.parametrize(
    "args,tier",
    [
        ((20, 0.6, 0.9, 1.0, 50.0), "TIER_1_SWIR_CLEAR"),
        ((2, 0.6, 0.9, 1.0, 3.0), "TIER_2_SO2_AUGMENTED"),
        ((20, 0.6, 0.9, 0.0, 3.0), "TIER_2_SO2_AUGMENTED"),
        ((20, 0.6, 0.2, 1.0, 3.0), "TIER_2_SO2_AUGMENTED"),
        ((20, 0.1, 0.2, 0.0, 50.0), "TIER_3_DARK_ENCLOSED_BLINDSPOT"),
        ((0, None, None, None, None), "TIER_3_DARK_ENCLOSED_BLINDSPOT"),
    ],
)
def test_every_plant_gets_a_tier(args, tier):
    assert e.classify_tier(*args, PARAMS.atlas) == tier


# ---- registry rules (SPEC section 2 and 4) ----------------------------------
def test_atlas_registry_obeys_the_spec():
    plants = yaml.safe_load(Path("config/a1_global_atlas.yaml").read_text(encoding="utf-8"))["plants"]
    assert 40 <= len(plants) <= 50 and len({p["plant_id"] for p in plants}) == len(plants)
    assert not {p["country"] for p in plants} & {"CN"}
    assert not any(word in p["name"].lower() for p in plants for word in ("nucor", "steel dynamics"))
    assert {p["region"] for p in plants} == {"North America", "South America", "Europe", "Japan/Korea", "India",
                                             "Indonesia", "Australia", "Africa"}


def test_benchmark_sites_are_complete():
    sites = yaml.safe_load(Path("config/a1_ground_truth_events.yaml").read_text(encoding="utf-8"))["sites"]
    assert len(sites) == 8
    for s in sites:
        assert s["window"]["start"] < s["window"]["end"]
        schedule = [EquityPeriod(**period) for period in s["equity"]]
        assert e.resolve_equity_share(schedule, s["window"]["start"]) > 0


def test_coverage_config_has_no_source_pkgs():
    import tomllib

    run = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["tool"]["coverage"]["run"]
    assert "source_pkgs" not in run
