"""Engine maths, checked against hand-computed values."""
from datetime import date, datetime, timedelta, timezone
from math import sqrt
from pathlib import Path

import numpy as np
import pytest
import yaml
from pydantic import ValidationError

from orbital_core.models import EquityPeriod
from pyrosmelt import engine as e

PARAMS = e.EngineParams(**yaml.safe_load(Path("config/engine_params.yaml").read_text(encoding="utf-8")))
UTC = timezone.utc
SRC = "unit-test"


def at(*args):
    return datetime(*args, tzinfo=UTC)


K = PARAMS.kalman
BF, CU = "steel_blast_furnace", "primary_copper_smelter"


def s2(when, tai=0.5, b12=0.6, score=1.0, clear=True, latency_h=6):
    return e.S2Pass(site_id="X", event_time_utc=when, knowledge_time_utc=when + timedelta(hours=latency_h),
                    source_attribution=SRC, item_id="i", ring_clear_ratio=1.0 if clear else 0.1, is_clear=clear,
                    tai_max=tai if clear else None, b12_peak=b12 if clear else None, heat_score=score if clear else None, hot_pixel_count=int(clear and score >= 1.0))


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
def test_americas_afternoon_pass_survives_midnight_and_counts_once():
    late = s2(at(2026, 12, 12, 18, 30))  # known 00:30 UTC next day
    assert [len(e.newly_known([late], date(2026, 12, d), 1)) for d in (11, 12, 13, 14)] == [0, 0, 1, 0]


def test_newly_known_is_sorted_and_skips_invalid_and_stale():
    a, b = s2(at(2026, 1, 2, 8)), s2(at(2026, 1, 2, 10))
    bad = s2(at(2026, 1, 2, 11)).model_copy(update={"is_valid": False})
    stale = s2(at(2025, 12, 30, 10), latency_h=72)
    assert e.newly_known([b, bad, stale, a], date(2026, 1, 2), 1) == [a, b]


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


# ---- Kalman filter ---------------------------------------------------------
def reading(value, variance, sensor="S2_SWIR"):
    return e.Measurement(sensor=sensor, value=value, variance=variance)


def test_one_reading_matches_the_textbook_update():
    z, var = 0.6, 0.05
    got = e.step_kalman(z, var, [reading(1.0, K.R_swir)], K)
    predicted = 0.05 + 0.003
    gain = predicted / (predicted + 0.08)
    assert got.z_var_predicted == pytest.approx(predicted) and got.kalman_gain == pytest.approx(gain)
    assert got.z_mean == pytest.approx(0.6 + gain * 0.4) and got.z_var == pytest.approx((1 - gain) * predicted)


def test_two_sensors_combine_like_inverse_variances():
    """Readings are fused by their noise. The old rule let the first sensor overwrite the others."""
    s2_reading, so2_reading = reading(1.0, K.R_swir), reading(0.0, K.R_so2, "SO2_DOWNWIND")
    got = e.step_kalman(0.5, 0.1, [s2_reading, so2_reading], K)
    p = 0.1 + K.Q
    weights = [1 / p, 1 / K.R_swir, 1 / K.R_so2]
    assert got.z_mean == pytest.approx((0.5 * weights[0] + 1.0 * weights[1]) / sum(weights))
    assert got.z_var == pytest.approx(1 / sum(weights)) and got.kalman_gain == pytest.approx(1 - got.z_var / p)
    assert e.step_kalman(0.5, 0.1, [so2_reading, s2_reading], K) == got


def test_noisier_sensors_move_the_estimate_less():
    moves = [e.step_kalman(0.5, 0.1, [reading(1.0, r)], K).z_mean for r in (K.R_statutory, K.R_swir, K.R_viirs, K.R_so2)]
    assert moves == sorted(moves, reverse=True) and moves[0] > 0.99


def test_cloud_gap_keeps_the_mean_and_widens_the_variance():
    """A cold furnace must still read cold after a month of cloud."""
    z, var, seen = 0.02, 0.03, []
    for _ in range(30):
        step = e.step_kalman(z, var, [], K)
        assert step.z_mean == 0.02 and step.kalman_gain == 0.0 and step.z_var == pytest.approx(var + K.Q)
        z, var = step.z_mean, step.z_var
        seen.append(e.posterior_band(z, var, K.band_k))
    assert [b.high for b in seen] == sorted(b.high for b in seen) and all(b.low == 0.0 for b in seen)
    for _ in range(200):
        var = e.step_kalman(z, var, [], K).z_var
    assert var == K.P_max


def test_band_comes_from_the_posterior_variance():
    band = e.posterior_band(0.5, 0.01, K.band_k)
    assert (band.low, band.mid, band.high) == pytest.approx((0.5 - 1.645 * sqrt(0.01), 0.5, 0.5 + 1.645 * sqrt(0.01)))
    assert e.posterior_band(0.95, 0.04, K.band_k).high == 1.0


# ---- detection rate ---------------------------------------------------------
def look(hot, rate=PARAMS.detection[CU]):
    return e.Measurement(sensor="S2_SWIR", value=float(hot), variance=K.R_swir, rate=rate, hit_or_miss=True)


def follow(z, var, looks, days_between=5):
    """The estimate after each of several passes, one every few days."""
    path = []
    for m in looks:
        for _ in range(days_between - 1):
            var = e.step_kalman(z, var, [], K).z_var
        step = e.step_kalman(z, var, [m], K, days_between)
        z, var = step.z_mean, step.z_var
        path.append(z)
    return path, var


def test_observation_equation_by_hand():
    rate = e.DetectionRate(p_det=0.8, p_false=0.05)  # slope 0.75
    z, p = 0.6, 0.10 + K.Q
    expected, chance = 0.05 + 0.75 * 0.6, 0.6 * 0.8 * 0.2 + 0.4 * 0.05 * 0.95
    known = 0.75**2 * p  # p is below z (1 - z)
    for hot in (True, False):
        got = e.step_kalman(z, 0.10, [look(hot, rate)], K)
        assert got.z_mean == pytest.approx(z + 0.75 * p / (known + chance) * (hot - expected))
        assert chance > K.R_swir and got.kalman_gain == pytest.approx(known / (known + chance))
        assert got.z_var == pytest.approx(p * (1 - known / (known + chance)))
    so2_reading = e.Measurement(sensor="SO2_DOWNWIND", value=0.3, variance=K.R_so2, rate=rate)
    gain = 0.75 * p / (known + K.R_so2)
    assert e.step_kalman(z, 0.10, [so2_reading], K).z_mean == pytest.approx(z + gain * (0.3 - expected))


def test_an_undecided_plant_gets_the_exact_bayes_answer():
    rate = PARAMS.detection[CU]
    hot, cold = (e.step_kalman(0.5, 0.25, [look(h)], K).z_mean for h in (True, False))
    assert hot == pytest.approx(rate.p_det / (rate.p_det + rate.p_false), abs=0.001)
    assert cold == pytest.approx((1 - rate.p_det) / (2 - rate.p_det - rate.p_false), abs=0.001)


@pytest.mark.parametrize("process", [BF, CU])
def test_one_cold_pass_is_weak_and_only_repeated_ones_mean_a_stop(process):
    rate = PARAMS.detection[process]
    _, var = follow(0.5, 0.25, [look(True, rate)] * 12)
    path, stopped_var = follow(1.0, var, [look(False, rate)] * 5)
    assert path[0] > 0.8 and path[1] < 0.5 and path[3] < 0.1 and path == sorted(path, reverse=True)
    back, _ = follow(1.0, var, [look(False, rate), look(True, rate), look(True, rate)])
    assert back[-1] > 0.95  # one miss between hits is forgotten
    restart, _ = follow(0.0, stopped_var, [look(True, rate)])
    assert restart[0] > 3 * (1.0 - path[0])  # a hit over a stopped plant says far more than a miss over a running one


def test_the_more_often_a_running_plant_misses_the_less_one_miss_says():
    drops = [1.0 - follow(1.0, 0.1, [look(False, e.DetectionRate(p_det=d, p_false=0.013))])[0][0] for d in (0.4, 0.6, 0.8, 0.95)]
    assert drops == sorted(drops) and drops[0] < 0.05


def test_range_is_never_narrower_than_with_a_direct_sensor():
    """Holds for every state, uncertainty, gap and detection rate."""
    for z in np.linspace(0, 1, 11):
        for var in (0.001, 0.01, 0.05, 0.25):
            for p_det in (0.3, 0.6, 0.9, 0.99):
                for days in (1, 10, 100):
                    direct = e.step_kalman(z, var, [reading(1.0, K.R_swir)], K).z_var
                    got = e.step_kalman(z, var, [look(True, e.DetectionRate(p_det=p_det, p_false=0.013))], K, days)
                    assert direct <= got.z_var + 1e-12 and got.z_var < got.z_var_predicted


def test_a_plant_without_readings_keeps_the_full_range_and_a_sparse_quarter_goes_back_to_it():
    start = date(2026, 7, 1)
    blind = e.run_daily_series("X", start, start + timedelta(days=91), [], [], {}, None, PARAMS, SRC, CU)
    assert all((d.utilization.low, d.utilization.mid, d.utilization.high) == (0.0, 0.5, 1.0) for d in blind)
    sparse = e.run_daily_series("X", start, start + timedelta(days=91), [s2(at(2026, 7, 2, 10))], [], {}, None, PARAMS, SRC, CU)
    widths = [d.utilization.high - d.utilization.low for d in sparse[2:]]
    assert widths == sorted(widths) and sparse[1].utilization.low > 0.3 and sparse[-1].utilization.low < 0.2


def test_detection_rates_must_make_sense():
    with pytest.raises(ValidationError, match="p_false < p_det"):
        e.DetectionRate(p_det=0.1, p_false=0.2)
    assert set(PARAMS.detection) == {BF, CU, "so2"}


def test_sensor_noise_must_stay_in_order():
    with pytest.raises(ValidationError, match="R_statutory < R_swir"):
        e.KalmanParams(**{**K.model_dump(), "R_viirs": 0.01})


def test_night_fire_rate_counts_days_not_fires():
    def fire(day, frp=5.0):
        return e.ViirsNightDetection(site_id="X", event_time_utc=at(2022, 1, day, 9), knowledge_time_utc=at(2022, 1, day, 12),
                                     source_attribution=SRC, frp_mw=frp, distance_km=0.3, satellite="N20")

    periods = [(date(2022, 1, 1), date(2022, 1, 5)), (date(2022, 1, 11), date(2022, 1, 15))]
    fires = [fire(2), fire(2), fire(3, frp=0.5), fire(8), fire(15)]  # twice in a night, too weak, outside the periods, last day
    assert e.night_fire_rate(fires, periods, PARAMS.state_space) == pytest.approx(0.2)
    assert e.night_fire_rate(fires, [], PARAMS.state_space) == 0.0


def miami(nights, fires=(), passes=(), two_satellites=lambda day: True, site="FCX_MIAMI_AZ"):
    """One reading a night from 2022-07-01 on. fires and passes list the nights on which something was seen."""
    start = date(2022, 7, 1)
    when = lambda n: at(2022, 7, 1, 9) + timedelta(days=n)
    seen = [e.ViirsNightDetection(site_id=site, event_time_utc=when(n), knowledge_time_utc=when(n) + timedelta(hours=3),
                                  source_attribution=SRC, frp_mw=5.0, distance_km=0.3, satellite="N20") for n in fires]
    satellites = {start + timedelta(days=n): 2 if two_satellites(n) else 1 for n in range(nights)}
    return e.run_daily_series(site, start, start + timedelta(days=nights - 1), list(passes), seen, {}, None, PARAMS, SRC, CU,
                              satellites_by_night=satellites)


LONGEST = PARAMS.night_fire_silence.longest_while_running["FCX_MIAMI_AZ"]


def test_no_silence_that_clouds_caused_while_running_lowers_the_estimate():
    daily = miami(10 + LONGEST, fires=range(10))
    top = daily[9].z_mean
    assert all(d.z_mean == top and d.sensors_used == () for d in daily[10:])


def test_only_the_nights_beyond_the_longest_known_silence_pull_down_and_only_gently():
    daily = miami(10 + LONGEST + 12, fires=range(10))
    silent = [d for d in daily if d.sensors_used]
    assert [d.sensors_used for d in silent[10:]] == [("VIIRS_SILENCE",)] * 12
    before, first = daily[9 + LONGEST], daily[10 + LONGEST]
    noise = K.R_viirs * (LONGEST + 1)
    gain = first.z_var_predicted / (first.z_var_predicted + noise)
    assert first.z_mean == pytest.approx(before.z_mean * (1 - gain)) and first.kalman_gain == pytest.approx(gain) and gain < 0.04
    assert noise > K.R_so2  # the weakest reading of all
    assert 0.6 < daily[-1].z_mean < 0.8  # 27 silent nights: doubt, not a verdict


def test_one_fire_starts_the_count_again():
    daily = miami(40, fires=[0, 1, 2, 18])
    assert not any("VIIRS_SILENCE" in d.sensors_used for d in daily[:18 + LONGEST + 1])
    assert daily[18 + LONGEST + 1].sensors_used == ("VIIRS_SILENCE",)


def test_nights_without_satellite_data_are_not_silence():
    assert not any(d.sensors_used for d in miami(60, two_satellites=lambda n: False))
    assert not any(d.sensors_used for d in e.run_daily_series("FCX_MIAMI_AZ", date(2022, 7, 1), date(2022, 9, 1), [], [], {}, None, PARAMS, SRC, CU))
    gap = miami(LONGEST + 6, two_satellites=lambda n: n not in (3, 4, LONGEST + 3))  # two gaps delay it, the third pauses it
    assert [i for i, d in enumerate(gap) if d.sensors_used] == [LONGEST + 2, LONGEST + 4, LONGEST + 5]


def test_silence_is_read_only_where_it_was_measured():
    for plant in ("ASARCO_HAYDEN_AZ", "FCX_GRESIK_PT_SMELTING", "SCC_ILO"):
        assert not any(d.sensors_used for d in miami(90, site=plant))


def test_silence_adds_to_a_cold_pass_and_never_weakens_it():
    cold = s2(at(2022, 7, 1, 10) + timedelta(days=10 + LONGEST + 5), score=0.0)
    with_silence = miami(10 + LONGEST + 6, fires=range(10), passes=[cold])
    without = miami(10 + LONGEST + 6, fires=range(10), passes=[cold], site="OTHER")
    assert with_silence[-1].sensors_used == ("S2_SWIR", "VIIRS_SILENCE")
    assert with_silence[-1].z_mean < without[-1].z_mean - 0.05 < 0.6
    # Silence is not a look: on the same day, the cold pass still gets the drift of all days since the last look.
    cold_reading = e.Measurement(sensor="S2_SWIR", value=0.0, variance=K.R_swir, rate=PARAMS.detection[CU], hit_or_miss=True)
    quiet = e.Measurement(sensor="VIIRS_SILENCE", value=0.0, variance=2.56, is_look=False)
    step = lambda *readings: e.step_kalman(0.999, 0.08, readings, K, days_unseen=16).z_mean
    assert step(quiet, cold_reading) < step(cold_reading)
    assert step(quiet.model_copy(update={"is_look": True}), cold_reading) > step(cold_reading)  # what would go wrong otherwise


def test_a_site_that_never_looks_hot_is_not_read_optically():
    p = PARAMS.state_space
    hot, cold, cloudy = s2(at(2026, 1, 1, 10)), s2(at(2026, 1, 2, 10), score=0.0), s2(at(2026, 1, 3, 10), clear=False)
    assert e.optical_hit_rate([hot, cold, cloudy]) == 0.5 and e.optics_usable([hot, cold], p)
    assert not e.optics_usable([cold] * 5, p) and not e.optics_usable([cloudy], p)


def anchor(when, known=None, reading=0.0):
    return e.StatutoryAnchor(site_id="X", event_id="N1", reading=reading, event_time_utc=when,
                             knowledge_time_utc=known or when, source_attribution="WARN_ACT N1")


def test_statutory_notice_pins_one_day_only():
    start = date(2025, 7, 13)
    daily = e.run_daily_series("X", start, start + timedelta(days=4), [], [], {}, None, PARAMS, SRC, BF, [anchor(at(2025, 7, 15))])
    assert [d.statutory_anchor_flag for d in daily] == [False, False, True, False, False]
    assert [d.sensors_used for d in daily] == [(), (), ("STATUTORY",), (), ()]
    assert daily[1].z_mean == 0.5 and daily[2].z_mean < 0.001 and daily[2].kalman_gain > 0.999
    assert daily[2].z_var < K.R_statutory < daily[3].z_var < daily[4].z_var
    assert daily[2].source_attribution.endswith("WARN_ACT N1") and daily[4].source_attribution == SRC
    assert all(d.pit_safe for d in daily)
    late = anchor(at(2025, 7, 15), known=at(2025, 9, 1))
    after = e.run_daily_series("X", start, start + timedelta(days=4), [], [], {}, None, PARAMS, SRC, BF, [late])
    assert [d.pit_safe for d in after] == [True, True, False, False, False]


SCHEDULE = [
    EquityPeriod(effective_from=date(2000, 1, 1), effective_to=date(2024, 6, 29), equity_share=0.1926),
    EquityPeriod(effective_from=date(2024, 6, 30), equity_share=0.3218),
]


def six_days():
    """S2 on day 1, cloud on day 2, a VIIRS fire on day 4 seen by two satellites, late SO2 on day 6."""
    start, end = date(2024, 6, 27), date(2024, 7, 2)
    passes = [s2(at(2024, 6, 27, 10)), s2(at(2024, 6, 28, 10), clear=False)]
    fire = e.ViirsNightDetection(site_id="X", event_time_utc=at(2024, 6, 30, 1), knowledge_time_utc=at(2024, 6, 30, 4),
                                 source_attribution=SRC, frp_mw=2.0, distance_km=0.2, satellite="N20")
    weak = fire.model_copy(update={"frp_mw": 0.5, "event_time_utc": at(2024, 7, 1, 1), "knowledge_time_utc": at(2024, 7, 1, 4)})
    twin = fire.model_copy(update={"satellite": "N21"})
    signals = {date(2024, 7, 2): e.So2WeekSignal(downwind_hours=5, background_hours=5, delta=2.0, pit_safe=False)}
    return e.run_daily_series("X", start, end, passes, [fire, twin, weak], signals, 4.0, PARAMS, SRC, CU), signals


def test_daily_series_uses_each_reading_once():
    daily, signals = six_days()
    assert [d.sensors_used for d in daily] == [("S2_SWIR",), (), (), ("VIIRS_NIGHT",), (), ("SO2_DOWNWIND",)]
    assert [d.pit_safe for d in daily] == [True] * 5 + [False]
    noise = {"VIIRS_NIGHT": K.R_viirs, "SO2_DOWNWIND": K.R_so2}
    slope = {"VIIRS_NIGHT": 1.0, "SO2_DOWNWIND": 0.604 - 0.009}
    before = K.P_initial
    assert daily[0].z_mean == e.step_kalman(K.z_initial, K.P_initial, [look(True)], K).z_mean
    for d in daily:
        assert d.z_var_predicted == pytest.approx(min(K.P_max, before + K.Q)) and d.utilization.mid == d.z_mean
        if d.sensors_used:
            assert d.z_var < d.z_var_predicted
            for sensor in set(d.sensors_used) & set(noise):
                known = slope[sensor] ** 2 * d.z_var_predicted
                assert d.kalman_gain == pytest.approx(known / (known + noise[sensor]))
        else:
            assert d.kalman_gain == 0.0 and d.z_var == d.z_var_predicted > before
        before = d.z_var
    # Without a usable reference, SO2 is ignored rather than guessed.
    end = date(2024, 7, 2)
    assert e.run_daily_series("X", end, end, [], [], signals, None, PARAMS, SRC, CU)[0].sensors_used == ()


# ---- quarterly equity tonnes -----------------------------------------------
def test_quarterly_tonnes_follow_the_equity_switch():
    daily, _ = six_days()
    q2, q3 = e.aggregate_quarterly(daily, SCHEDULE, 365_250.0, 365.25, "FCX")
    assert (q2.quarter, q2.days, q3.quarter, q3.days) == ("2024Q2", 4, "2024Q3", 2)
    mids = [d.z_mean for d in daily]
    # 365,250 t a year is 1,000 t a day; the share changes on the fourth day.
    expected = 1000 * (sum(mids[:3]) * 0.1926 + mids[3] * 0.3218)
    assert q2.equity_production_tonnes.mid == pytest.approx(expected)
    assert q2.equity_weighted_utilization.mid == pytest.approx(expected / 4000)
    assert q2.equity_capacity_tonnes == pytest.approx(1000 * (3 * 0.1926 + 0.3218))
    lows = [d.utilization.low for d in daily]
    assert q3.equity_production_tonnes.low == pytest.approx(1000 * 0.3218 * sum(lows[4:]))
    assert q3.utilization.mid == pytest.approx(sum(mids[4:]) / 2) and q3.nameplate_capacity_tpy == 365_250.0
    assert q2.sensor_days == {"S2_SWIR": 1, "VIIRS_NIGHT": 1} and q2.observed_day_share == 0.5
    assert q2.pit_safe and not q3.pit_safe and q2.issuer_ticker == "FCX"


def test_issuer_rollup_adds_units_and_ignores_unlisted_owners():
    daily, _ = six_days()
    big, small, private = (e.aggregate_quarterly(daily, SCHEDULE, k, 365.25, t)[0]
                           for k, t in ((300_000.0, "FCX"), (100_000.0, "FCX"), (900_000.0, None)))
    blind = small.model_copy(update={"observed_day_share": 0.0, "pit_safe": False, "source_attribution": "other"})
    (issuer,) = e.rollup_issuers([("copper_anode", big), ("copper_anode", blind), ("copper_anode", private)])
    assert (issuer.issuer_ticker, issuer.quarter, issuer.units) == ("FCX", "2024Q2", ["X", "X"])
    for side in ("low", "mid", "high"):
        both = getattr(big.equity_production_tonnes, side) + getattr(small.equity_production_tonnes, side)
        assert getattr(issuer.equity_production_tonnes, side) == pytest.approx(both)
        assert getattr(issuer.equity_weighted_utilization, side) == pytest.approx(both / issuer.equity_capacity_tonnes)
    assert issuer.nameplate_capacity_tpy == 400_000.0
    assert issuer.observed_day_share == pytest.approx(0.5 * 0.75) and not issuer.pit_safe
    assert issuer.source_attribution == f"other; {SRC}"


def test_issuer_rollup_refuses_to_mix_products_or_periods():
    daily, _ = six_days()
    q = e.aggregate_quarterly(daily, SCHEDULE, 1000.0, 365.25, "FCX")[0]
    with pytest.raises(ValueError, match="differ"):
        e.rollup_issuers([("copper_anode", q), ("hot_metal", q)])
    with pytest.raises(ValueError, match="differ"):
        e.rollup_issuers([("copper_anode", q), ("copper_anode", q.model_copy(update={"days": 3}))])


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


def test_every_plant_has_capacity_and_issuer_units_add_up():
    atlas = yaml.safe_load(Path("config/a1_global_atlas.yaml").read_text(encoding="utf-8"))
    capacity = {p["plant_id"]: p["nameplate_capacity_tpy"] for p in atlas["plants"]}
    assert all(k > 0 for k in capacity.values())
    assert all("issuer_ticker" in p and p["capacity_basis"] and p["capacity_source"] for p in atlas["plants"])
    units = atlas["issuer_units"]
    assert {u["issuer_ticker"] for u in units} == {"CLF", "FCX", "SCCO"}
    for plant in {u["plant_id"] for u in units}:
        assert sum(u["nameplate_capacity_tpy"] for u in units if u["plant_id"] == plant) == capacity[plant]
    gresik = [EquityPeriod(**p) for u in units if u["unit_id"] == "FCX_GRESIK_PT_SMELTING" for p in u["equity"]]
    assert e.resolve_equity_share(gresik, date(2024, 6, 29)) == 0.1926
    assert e.resolve_equity_share(gresik, date(2024, 6, 30)) == 0.3218


def test_benchmark_sites_are_complete():
    sites = yaml.safe_load(Path("config/a1_ground_truth_events.yaml").read_text(encoding="utf-8"))["sites"]
    assert len(sites) == 8
    for s in sites:
        assert s["window"]["start"] < s["window"]["end"]
        schedule = [EquityPeriod(**period) for period in s["equity"]]
        assert e.resolve_equity_share(schedule, s["window"]["start"]) > 0
        assert s["nameplate_capacity_tpy"] > 0 and s["issuer_ticker"] and s["process"] in PARAMS.detection
        assert all(r["start"] < r["end"] for r in s["running_reference"])


def test_coverage_config_has_no_source_pkgs():
    import tomllib

    run = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["tool"]["coverage"]["run"]
    assert "source_pkgs" not in run
