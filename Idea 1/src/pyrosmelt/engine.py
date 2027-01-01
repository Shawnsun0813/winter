"""Deterministic A1 engine: heat score, wind-gated SO2, daily Kalman filter, equity tonnage.

No network, no files, no LLM. Every threshold arrives through EngineParams (YAML).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from math import sqrt
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from orbital_core.geometry import is_monitor_downwind, plume_offset_deg
from orbital_core.models import (
    DailyUtilization,
    EquityPeriod,
    IssuerQuarter,
    LowMidHighRange,
    ObservabilityTier,
    QuarterlySignal,
    SensorObservationBase,
    resolve_equity_share,
)


# ---- parameters (loaded from config/engine_params.yaml) --------------------
class _Params(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class ReflectanceParams(_Params):
    reflectance_scale: float
    boa_offset: float
    baseline_with_offset: float
    scl_clear_classes: tuple[int, ...]
    ring_clear_min: float


class OpticalParams(_Params):
    tai_off: float
    tai_on: float
    b12_peak_min: float
    b12_ramp_start: float
    b12_floor: float
    nhi_swir_min: float
    delta_b12_min: float
    delta_b12_ring_percentile: float


class StateSpaceParams(_Params):
    staleness_days_max: int
    viirs_min_frp_mw: float
    min_reference_hit_rate: float


class KalmanParams(_Params):
    Q: float = Field(gt=0.0)
    R_statutory: float = Field(gt=0.0)
    R_swir: float = Field(gt=0.0)
    R_viirs: float = Field(gt=0.0)
    R_so2: float = Field(gt=0.0)
    P_max: float = Field(gt=0.0)
    z_initial: float = Field(ge=0.0, le=1.0)
    P_initial: float = Field(gt=0.0)
    viirs_reading: float = Field(ge=0.0, le=1.0)
    band_k: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _noise_order(self) -> "KalmanParams":
        if not self.R_statutory < self.R_swir < self.R_viirs < self.R_so2:
            raise ValueError("need R_statutory < R_swir < R_viirs < R_so2")
        return self


class DetectionRate(_Params):
    """Average reading of a sensor while a plant runs (p_det) and while it stands still (p_false)."""

    p_det: float = Field(lt=1.0)
    p_false: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _running_reads_higher(self) -> "DetectionRate":
        if not self.p_false < self.p_det:
            raise ValueError("need p_false < p_det")
        return self


class SilenceParams(_Params):
    min_satellites: int = Field(ge=1)
    longest_while_running: dict[str, int]  # per plant; a plant that is not listed gets no silence reading


class So2Params(_Params):
    half_cone_deg: float
    wind_speed_min_ms: float
    solar_hour_start: float
    solar_hour_end: float
    trailing_days: int
    min_valid_hours: int
    upwind_offset_min_deg: float
    min_reference_delta: float
    min_contrast: float


class AtlasParams(_Params):
    min_clear_passes: int
    tier1_tai_p90_min: float
    tier1_b12_p90_min: float
    tier1_heat_p90_min: float
    tier2_so2_max_km: float


class EngineParams(_Params):
    sentinel2: ReflectanceParams
    optical: OpticalParams
    state_space: StateSpaceParams
    kalman: KalmanParams
    detection: dict[str, DetectionRate]  # one entry per process class, plus so2
    night_fire_silence: SilenceParams
    so2: So2Params
    atlas: AtlasParams


# ---- observations ----------------------------------------------------------
class S2Pass(SensorObservationBase):
    item_id: str
    ring_clear_ratio: float = Field(ge=0.0, le=1.0)
    is_clear: bool
    tai_max: float | None = None
    b12_peak: float | None = None
    b11_at_peak: float | None = None
    ring_b12_background: float | None = None
    nhi_swir_at_best: float | None = None
    delta_b12_at_best: float | None = None
    heat_score: float | None = None
    hot_pixel_count: int = 0


class ViirsNightDetection(SensorObservationBase):
    frp_mw: float = Field(ge=0.0)
    distance_km: float = Field(ge=0.0)
    satellite: str


class So2Hour(SensorObservationBase):
    station_id: str
    value: float
    unit: str
    is_archival_lagged: bool = False


class WindHour(SensorObservationBase):
    station_id: str
    wind_speed_ms: float
    wind_from_deg: float


class So2WeekSignal(BaseModel):
    """Trailing-window monitor reading: downwind median minus upwind background median."""

    downwind_hours: int
    background_hours: int
    delta: float | None
    pit_safe: bool


class StatutoryAnchor(SensorObservationBase):
    """An official notice that names a unit and the day it stops. Read as y = reading on that one day."""

    event_id: str
    reading: float = Field(ge=0.0, le=1.0)


class Measurement(BaseModel):
    """One reading y = p_false + (p_det - p_false) * z + noise. Without a rate the sensor reads z directly.

    hit_or_miss marks a yes/no reading, where chance decides part of the outcome: a running plant can look cold.
    is_look is false for silence: nobody saw the plant that day, so its state may have changed since the last real look.
    """

    model_config = ConfigDict(frozen=True)
    sensor: str
    value: float
    variance: float
    rate: DetectionRate | None = None
    hit_or_miss: bool = False
    is_look: bool = True


class KalmanStep(BaseModel):
    model_config = ConfigDict(frozen=True)
    z_mean: float
    z_var: float
    z_var_predicted: float
    kalman_gain: float


# ---- optical ---------------------------------------------------------------
def _clip01(value: float) -> float:
    return min(1.0, max(0.0, value))


def needs_boa_offset(baseline: float, offset_already_applied: bool, p: ReflectanceParams) -> bool:
    """Baseline 04.00 guard: subtract the offset once, and only if nobody has done it yet."""
    return baseline >= p.baseline_with_offset and not offset_already_applied


def to_reflectance(
    dn: np.ndarray, baseline: float, offset_already_applied: bool, p: ReflectanceParams
) -> np.ndarray:
    refl = dn.astype("float64") * p.reflectance_scale
    if needs_boa_offset(baseline, offset_already_applied, p):
        refl = refl + p.boa_offset
    return np.clip(refl, 0.0, None)


def ring_clear_ratio(scl: np.ndarray, ring_mask: np.ndarray, p: ReflectanceParams) -> float:
    """Share of cloud-ring pixels classed as clear. Never looks inside the hot core."""
    ring = scl[ring_mask]
    return float(np.isin(ring, p.scl_clear_classes).mean()) if ring.size else 0.0


def compute_core_heat(
    b12: np.ndarray,
    b11: np.ndarray,
    b8a: np.ndarray,
    core_mask: np.ndarray,
    ring_mask: np.ndarray,
    p: OpticalParams,
) -> dict[str, float | int | None]:
    """Heat inside the core, judged against the ground around it.

    tai_max is the raw index, max of (B12 - B8A) / (B12 + B8A), ignoring near-black pixels.
    heat_score and hot_pixel_count also need the two physical gates in optical_firing_score.
    The values at the best pixel are the brightest pixel's when nothing passes.
    """
    core12, core11, core8 = b12[core_mask], b11[core_mask], b8a[core_mask]
    ring12 = b12[ring_mask]
    background = float(np.percentile(ring12, p.delta_b12_ring_percentile)) if ring12.size else None
    peak = float(core12.max()) if core12.size else None
    bright = core12 >= p.b12_floor
    out: dict[str, float | int | None] = {
        "tai_max": None, "b12_peak": peak, "b11_at_peak": None, "ring_b12_background": background,
        "nhi_swir_at_best": None, "delta_b12_at_best": None, "heat_score": None, "hot_pixel_count": 0,
    }
    if background is None or not core12.size:
        return out
    if not bright.any():
        return {**out, "tai_max": 0.0, "heat_score": 0.0}
    c12, c11, c8 = core12[bright], core11[bright], core8[bright]
    tai = (c12 - c8) / (c12 + c8)
    nhi = (c12 - c11) / (c12 + c11)
    delta = c12 - background
    score = optical_firing_score(tai, c12, nhi, delta, p)
    brightest = int(np.argmax(c12))
    best = int(np.argmax(score)) if score.max() > 0 else brightest
    return {
        **out,
        "tai_max": float(tai.max()),
        "b11_at_peak": float(c11[brightest]),
        "nhi_swir_at_best": float(nhi[best]),
        "delta_b12_at_best": float(delta[best]),
        "heat_score": float(score.max()),
        "hot_pixel_count": int((score >= 1.0).sum()),
    }


def optical_firing_score(
    tai: np.ndarray, b12: np.ndarray, nhi_swir: np.ndarray, delta_b12: np.ndarray, p: OpticalParams
) -> np.ndarray:
    """Per pixel: 0 at TAI <= tai_off, 1 at TAI >= tai_on with B12 >= b12_peak_min, linear between.

    Two physical gates then zero out sunlit desert and slag:
      slope     NHI_SWIR = (B12 - B11) / (B12 + B11). Glowing metal rises steeply from 1.6 to 2.2 um,
                sunlit ground is almost flat.
      contrast  delta_B12 = B12 - P90(B12 in the ring). A furnace stands out, uniform ground does not.
    One pixel must pass every test. Pairing the best values from different pixels made idle
    furnaces look alive.
    """
    spectral = np.clip((np.asarray(tai) - p.tai_off) / (p.tai_on - p.tai_off), 0.0, 1.0)
    bright = np.clip((np.asarray(b12) - p.b12_ramp_start) / (p.b12_peak_min - p.b12_ramp_start), 0.0, 1.0)
    physical = (np.asarray(nhi_swir) >= p.nhi_swir_min) & (np.asarray(delta_b12) >= p.delta_b12_min)
    return spectral * bright * physical


# ---- point-in-time lookup --------------------------------------------------
def end_of_utc_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=timezone.utc)


def newly_known(
    observations: Iterable[SensorObservationBase], day: date, staleness_days_max: int
) -> list[Any]:
    """Valid observations that became known during this UTC day, oldest first.

    Each one is used exactly once. An 18:00 UTC Americas pass is published after midnight,
    so it counts on the next day and is not lost.
    """
    cutoff = end_of_utc_day(day)
    fresh = [
        o
        for o in observations
        if o.is_valid
        and cutoff - timedelta(days=1) < o.knowledge_time_utc <= cutoff
        and (day - o.event_time_utc.date()).days <= staleness_days_max
    ]
    return sorted(fresh, key=lambda o: o.event_time_utc)


# ---- wind-gated SO2 --------------------------------------------------------
def local_solar_hour(when_utc: datetime, lon: float) -> float:
    return (when_utc.hour + when_utc.minute / 60.0 + lon / 15.0) % 24.0


def hour_key(when_utc: datetime) -> datetime:
    return when_utc.replace(minute=0, second=0, microsecond=0)


def compute_so2_signal(
    hours: Sequence[So2Hour],
    wind_by_hour: Mapping[datetime, WindHour],
    bearing_to_monitor_deg: float,
    lon: float,
    day: date,
    p: So2Params,
) -> So2WeekSignal:
    """Daytime, windy hours only: median downwind reading minus median upwind background."""
    cutoff = end_of_utc_day(day)
    earliest = cutoff - timedelta(days=p.trailing_days)
    down: list[float] = []
    back: list[float] = []
    pit_safe = True
    for h in hours:
        known = h.knowledge_time_utc <= cutoff
        in_window = earliest < h.event_time_utc <= cutoff
        if not (h.is_valid and in_window and (known or h.is_archival_lagged)):
            continue
        wind = wind_by_hour.get(hour_key(h.event_time_utc))
        solar = local_solar_hour(h.event_time_utc + timedelta(minutes=30), lon)
        if (
            wind is None
            or wind.wind_speed_ms < p.wind_speed_min_ms
            or not p.solar_hour_start <= solar < p.solar_hour_end
        ):
            continue
        if is_monitor_downwind(bearing_to_monitor_deg, wind.wind_from_deg, p.half_cone_deg):
            down.append(h.value)
        elif plume_offset_deg(bearing_to_monitor_deg, wind.wind_from_deg) > p.upwind_offset_min_deg:
            back.append(h.value)
        else:
            continue
        pit_safe = pit_safe and known
    enough = len(down) >= p.min_valid_hours and len(back) > 0
    delta = float(np.median(down) - np.median(back)) if enough else None
    return So2WeekSignal(
        downwind_hours=len(down), background_hours=len(back), delta=delta, pit_safe=pit_safe
    )


def reference_delta(signals: Iterable[So2WeekSignal], p: So2Params) -> float | None:
    """Typical excess while the plant was known to run. None = this monitor cannot see it."""
    deltas = [s.delta for s in signals if s.delta is not None]
    if not deltas:
        return None
    typical = float(np.median(deltas))
    return typical if typical >= p.min_reference_delta else None


def so2_firing_score(delta: float, ref_delta: float) -> float:
    return _clip01(delta / ref_delta)


# ---- daily Kalman filter ----------------------------------------------------
def optical_hit_rate(passes: Iterable[S2Pass]) -> float | None:
    """Share of clear passes that show hot pixels. None = no clear pass."""
    clear = [p for p in passes if p.is_clear and p.heat_score is not None]
    return sum(p.hot_pixel_count > 0 for p in clear) / len(clear) if clear else None


def optics_usable(reference_passes: Iterable[S2Pass], p: StateSpaceParams) -> bool:
    """A cold picture only means something at a site that does look hot while it runs."""
    rate = optical_hit_rate(reference_passes)
    return rate is not None and rate >= p.min_reference_hit_rate


def night_fire_rate(detections: Iterable[ViirsNightDetection], periods: Sequence[tuple[date, date]], p: StateSpaceParams) -> float:
    """Share of days with at least one strong enough night fire. Cloudy nights count as days without one."""
    days = sum((end - start).days + 1 for start, end in periods)
    lit = {v.event_time_utc.date() for v in detections if v.frp_mw >= p.viirs_min_frp_mw}
    return sum(any(start <= d <= end for start, end in periods) for d in lit) / days if days else 0.0


def count_silence(streak: int, fire: bool, satellites: int, p: SilenceParams) -> int:
    """Nights in a row without a fire. A night with too little satellite data is skipped, because no data is not no fire."""
    return 0 if fire else streak + (satellites >= p.min_satellites)


def correct(z: float, var: float, m: Measurement, drift: float) -> tuple[float, float]:
    """Kalman correction for one reading: new mean and new variance.

    For a yes/no reading two things change against the textbook:
      prior  A plant that is on or off can only vary by z * (1 - z) around z, plus drift for the days nobody looked.
             The filter's own variance is wider on purpose, and using all of it would overreact to a single miss.
      noise  The scatter of a miss while running and of a false alarm while stopped, weighted by z.
    Together they follow the exact two-state Bayes answer closely: one cold pass over a running plant says little,
    several in a row say a lot, and one hot pass over a stopped plant says a lot.
    The variance shrinks by the larger of chance noise and sensor variance, so the range is never narrower than with a
    sensor that reads z directly.
    """
    base, slope = (m.rate.p_false, m.rate.p_det - m.rate.p_false) if m.rate else (0.0, 1.0)
    prior, noise = var, m.variance
    if m.hit_or_miss and m.rate:
        prior = min(var, z * (1.0 - z) + drift)
        noise = z * m.rate.p_det * (1.0 - m.rate.p_det) + (1.0 - z) * m.rate.p_false * (1.0 - m.rate.p_false)
    known = slope**2 * prior
    gain = slope * prior / (known + noise)
    return _clip01(z + gain * (m.value - base - slope * z)), var * (1.0 - known / (known + max(noise, m.variance)))


def step_kalman(z: float, var: float, measurements: Sequence[Measurement], p: KalmanParams, days_unseen: int = 1) -> KalmanStep:
    """One day: let uncertainty grow by Q, then correct with each reading, weighted by its own noise.

    days_unseen counts the days since the last look at the plant, today included. The most precise reading goes last, so clipping
    to [0, 1] cannot disturb a statutory date. kalman_gain is the share of the day's variance that the readings removed.
    """
    predicted = min(p.P_max, var + p.Q)
    var, drift = predicted, p.Q * days_unseen
    for m in sorted(measurements, key=lambda m: m.variance, reverse=True):
        z, var = correct(z, var, m, drift)
        drift = 0.0 if m.is_look else drift  # a second reading on the same day finds a plant that was just looked at
    return KalmanStep(z_mean=z, z_var=var, z_var_predicted=predicted, kalman_gain=1.0 - var / predicted)


def posterior_band(z: float, var: float, k: float) -> LowMidHighRange:
    half = k * sqrt(var)
    return LowMidHighRange(low=_clip01(z - half), mid=z, high=_clip01(z + half))


def run_daily_series(
    site_id: str,
    start: date,
    end: date,
    passes: Sequence[S2Pass],
    detections: Sequence[ViirsNightDetection],
    so2_signals: Mapping[date, So2WeekSignal],
    ref_delta: float | None,
    params: EngineParams,
    source_attribution: str,
    process: str,
    anchors: Sequence[StatutoryAnchor] = (),
    satellites_by_night: Mapping[date, int] | None = None,
) -> list[DailyUtilization]:
    """Filter one unit day by day. process picks the detection rate of its class.

    A clear pass is read as hot or not hot, the same yes/no that the detection rate was measured with.
    satellites_by_night says how many fire satellites delivered data. Without it, missing fires are never read as a stop.
    pit_safe turns false for good once late-published data has entered the state.
    """
    k, stale = params.kalman, params.state_space.staleness_days_max
    z, var, pit_safe, days_unseen, streak = k.z_initial, k.P_initial, True, 0, 0
    silence, satellites = params.night_fire_silence, satellites_by_night or {}
    longest = silence.longest_while_running.get(site_id)
    clear = [o for o in passes if o.is_clear and o.heat_score is not None]
    hot_nights = [v for v in detections if v.frp_mw >= params.state_space.viirs_min_frp_mw]
    out: list[DailyUtilization] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        readings = [
            Measurement(sensor="S2_SWIR", value=float(o.hot_pixel_count > 0), variance=k.R_swir,
                        rate=params.detection[process], hit_or_miss=True)
            for o in newly_known(clear, day, stale)
        ]
        # Several satellites and pixels can report the same fire, so a night counts once.
        before, fire = streak, bool(newly_known(hot_nights, day, stale))
        streak = count_silence(streak, fire, satellites.get(day, 0), silence)
        if fire:
            readings.append(Measurement(sensor="VIIRS_NIGHT", value=k.viirs_reading, variance=k.R_viirs))
        # Neighbouring days share all but one night of the same window, so each counts for only a part of a reading.
        if longest is not None and streak > max(before, longest):
            readings.append(Measurement(sensor="VIIRS_SILENCE", value=0.0, variance=k.R_viirs * (longest + 1), is_look=False))
        signal = so2_signals.get(day)
        if signal is not None and signal.delta is not None and ref_delta is not None:
            score = so2_firing_score(signal.delta, ref_delta)
            readings.append(Measurement(sensor="SO2_DOWNWIND", value=score, variance=k.R_so2, rate=params.detection["so2"]))
            pit_safe = pit_safe and signal.pit_safe
        today = [a for a in anchors if a.is_valid and a.event_time_utc.date() == day]
        for a in today:
            readings.append(Measurement(sensor="STATUTORY", value=a.reading, variance=k.R_statutory))
            pit_safe = pit_safe and a.knowledge_time_utc <= end_of_utc_day(day)
        days_unseen += 1
        step = step_kalman(z, var, readings, k, days_unseen)
        z, var, days_unseen = step.z_mean, step.z_var, 0 if any(m.is_look for m in readings) else days_unseen
        out.append(
            DailyUtilization(
                site_id=site_id,
                event_time_utc=end_of_utc_day(day),
                knowledge_time_utc=end_of_utc_day(day),
                source_attribution="; ".join([source_attribution, *(a.source_attribution for a in today)]),
                day=day,
                utilization=posterior_band(z, var, k.band_k),
                statutory_anchor_flag=bool(today),
                sensors_used=tuple(sorted({m.sensor for m in readings})),
                pit_safe=pit_safe,
                **step.model_dump(),
            )
        )
    return out


# ---- quarterly equity tonnes -------------------------------------------------
def quarter_label(day: date) -> str:
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def weighted_sum(ranges: Sequence[LowMidHighRange], weights: Sequence[float]) -> LowMidHighRange:
    """Adds lows with lows and highs with highs, as if all errors pointed the same way. That is the wide, careful choice."""
    total = lambda side: sum(getattr(r, side) * w for r, w in zip(ranges, weights))
    return LowMidHighRange(low=total("low"), mid=total("mid"), high=total("high"))


def aggregate_quarterly(
    daily: Sequence[DailyUtilization],
    schedule: list[EquityPeriod],
    nameplate_capacity_tpy: float,
    days_per_year: float,
    issuer_ticker: str | None = None,
) -> list[QuarterlySignal]:
    """Per quarter: average activity, and sum over days of equity share x daily capacity x activity."""
    by_quarter: dict[str, list[DailyUtilization]] = {}
    for d in daily:
        by_quarter.setdefault(quarter_label(d.day), []).append(d)
    out = []
    for quarter, days in by_quarter.items():
        n, ranges = len(days), [d.utilization for d in days]
        shares = [resolve_equity_share(schedule, d.day) for d in days]
        tonnes = [share * nameplate_capacity_tpy / days_per_year for share in shares]
        out.append(
            QuarterlySignal(
                site_id=days[0].site_id,
                event_time_utc=days[-1].event_time_utc,
                knowledge_time_utc=days[-1].knowledge_time_utc,
                source_attribution=days[0].source_attribution,
                quarter=quarter,
                days=n,
                utilization=weighted_sum(ranges, [1.0 / n] * n),
                equity_weighted_utilization=weighted_sum(ranges, [s / n for s in shares]),
                nameplate_capacity_tpy=nameplate_capacity_tpy,
                equity_production_tonnes=weighted_sum(ranges, tonnes),
                equity_capacity_tonnes=sum(tonnes),
                issuer_ticker=issuer_ticker,
                sensor_days=dict(Counter(s for d in days for s in d.sensors_used)),
                observed_day_share=sum(bool(d.sensors_used) for d in days) / n,
                pit_safe=all(d.pit_safe for d in days),
            )
        )
    return out


def rollup_issuers(units: Iterable[tuple[str, QuarterlySignal]]) -> list[IssuerQuarter]:
    """Add up (product, unit quarter) pairs by issuer and quarter. All units must cover the same days and make one product."""
    groups: dict[tuple[str, str], list[tuple[str, QuarterlySignal]]] = {}
    for product, q in units:
        if q.issuer_ticker is not None:
            groups.setdefault((q.issuer_ticker, q.quarter), []).append((product, q))
    out = []
    for (ticker, quarter), members in sorted(groups.items()):
        rows = [q for _, q in members]
        if len({q.days for q in rows}) != 1 or len({product for product, _ in members}) != 1:
            raise ValueError(f"{ticker} {quarter}: units differ in days covered or in product")
        capacity = sum(q.equity_capacity_tonnes for q in rows)
        ranges = [q.equity_production_tonnes for q in rows]
        out.append(
            IssuerQuarter(
                site_id=ticker,
                event_time_utc=max(q.event_time_utc for q in rows),
                knowledge_time_utc=max(q.knowledge_time_utc for q in rows),
                source_attribution="; ".join(sorted({q.source_attribution for q in rows})),
                issuer_ticker=ticker,
                quarter=quarter,
                product=members[0][0],
                days=rows[0].days,
                units=[q.site_id for q in rows],
                nameplate_capacity_tpy=sum(q.nameplate_capacity_tpy for q in rows),
                equity_production_tonnes=weighted_sum(ranges, [1.0] * len(rows)),
                equity_capacity_tonnes=capacity,
                equity_weighted_utilization=weighted_sum(ranges, [1.0 / capacity] * len(rows)),
                observed_day_share=min(1.0, sum(q.observed_day_share * q.equity_capacity_tonnes for q in rows) / capacity),
                pit_safe=all(q.pit_safe for q in rows),
            )
        )
    return out


# ---- can two neighbouring furnaces be told apart? ---------------------------
class UnitSeparation(BaseModel):
    """How often two furnace boxes agree on the same clear passes."""

    shared_passes: int
    both_hot: int
    only_first: int
    only_second: int
    neither: int
    score_correlation: float | None


def compare_units(first: Sequence[S2Pass], second: Sequence[S2Pass]) -> UnitSeparation:
    """Match clear passes by satellite overpass and count agreement between two boxes."""
    clear = lambda passes: {p.event_time_utc: p for p in passes if p.is_clear and p.heat_score is not None}
    a, b = clear(first), clear(second)
    pairs = [(a[t], b[t]) for t in sorted(a.keys() & b.keys())]
    count = lambda x, y: sum((p.hot_pixel_count > 0) == x and (q.hot_pixel_count > 0) == y for p, q in pairs)
    left, right = np.array([p.heat_score for p, _ in pairs]), np.array([q.heat_score for _, q in pairs])
    varied = len(pairs) > 2 and left.std() > 0 and right.std() > 0
    return UnitSeparation(
        shared_passes=len(pairs), both_hot=count(True, True), only_first=count(True, False),
        only_second=count(False, True), neither=count(False, False),
        score_correlation=float(np.corrcoef(left, right)[0, 1]) if varied else None,
    )


# ---- atlas tiers -----------------------------------------------------------
def classify_tier(
    clear_passes: int,
    tai_p90: float | None,
    b12_p90: float | None,
    heat_p90: float | None,
    so2_station_km: float | None,
    p: AtlasParams,
) -> ObservabilityTier:
    """Tier 1 = heat visible somewhere in the plant complex, tier 2 = a public SO2 monitor is close, tier 3 = neither."""
    if (
        clear_passes >= p.min_clear_passes
        and tai_p90 is not None
        and b12_p90 is not None
        and tai_p90 >= p.tier1_tai_p90_min
        and b12_p90 >= p.tier1_b12_p90_min
        and heat_p90 is not None
        and heat_p90 >= p.tier1_heat_p90_min
    ):
        return "TIER_1_SWIR_CLEAR"
    if so2_station_km is not None and so2_station_km <= p.tier2_so2_max_km:
        return "TIER_2_SO2_AUGMENTED"
    return "TIER_3_DARK_ENCLOSED_BLINDSPOT"
