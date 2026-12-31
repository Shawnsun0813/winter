"""Deterministic A1 engine: heat score, wind-gated SO2, daily state-space, quarterly roll-up.

No network, no files, no LLM. Every threshold arrives through EngineParams (YAML).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from orbital_core.geometry import is_monitor_downwind, plume_offset_deg
from orbital_core.models import (
    EquityPeriod,
    LowMidHighRange,
    ObservabilityTier,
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
    swir_half_width: float
    viirs_min_frp_mw: float
    viirs_mid_floor: float
    viirs_low_floor: float
    so2_prev_weight: float
    so2_new_weight: float
    so2_half_width: float
    hold_low_step: float
    hold_high_step: float
    initial_low: float
    initial_mid: float
    initial_high: float


class So2Params(_Params):
    half_cone_deg: float
    wind_speed_min_ms: float
    solar_hour_start: float
    solar_hour_end: float
    trailing_days: int
    min_valid_hours: int
    upwind_offset_min_deg: float
    min_reference_delta: float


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


Operator = Literal["S2_SWIR", "VIIRS_NIGHT", "SO2_DOWNWIND", "HOLD"]


class DailyUtilization(SensorObservationBase):
    day: date
    utilization: LowMidHighRange
    operator: Operator
    pit_safe: bool = True


class QuarterlySignal(SensorObservationBase):
    quarter: str
    days: int
    utilization: LowMidHighRange
    equity_weighted_utilization: LowMidHighRange
    operator_days: dict[str, int]
    pit_safe: bool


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


def latest_fresh(
    observations: Iterable[SensorObservationBase], day: date, staleness_days_max: int
) -> Any | None:
    """Newest valid observation already known by the end of the UTC day and not too old.

    Allowing one day of staleness keeps an 18:00 UTC Americas pass, published after
    midnight UTC, from being lost.
    """
    cutoff = end_of_utc_day(day)
    fresh = [
        o
        for o in observations
        if o.is_valid
        and o.knowledge_time_utc <= cutoff
        and 0 <= (day - o.event_time_utc.date()).days <= staleness_days_max
    ]
    return max(fresh, key=lambda o: o.event_time_utc) if fresh else None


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


# ---- daily state-space -----------------------------------------------------
def _range(low: float, mid: float, high: float) -> LowMidHighRange:
    mid = _clip01(mid)
    return LowMidHighRange(low=min(_clip01(low), mid), mid=mid, high=max(_clip01(high), mid))


def step_state(
    prev: LowMidHighRange,
    s2_score: float | None,
    viirs_fresh: bool,
    s_so2: float | None,
    p: StateSpaceParams,
) -> tuple[LowMidHighRange, Operator]:
    """One day. Sensors are tried in priority order, never averaged together."""
    if s2_score is not None:
        w = p.swir_half_width
        return _range(s2_score - w, s2_score, s2_score + w), "S2_SWIR"
    if viirs_fresh:
        mid = max(prev.mid, p.viirs_mid_floor)
        return _range(max(prev.low, p.viirs_low_floor), mid, 1.0), "VIIRS_NIGHT"
    if s_so2 is not None:
        mid = p.so2_prev_weight * prev.mid + p.so2_new_weight * s_so2
        return _range(mid - p.so2_half_width, mid, mid + p.so2_half_width), "SO2_DOWNWIND"
    # Martingale hold: no news means no change in the estimate, only a wider range.
    return _range(prev.low - p.hold_low_step, prev.mid, prev.high + p.hold_high_step), "HOLD"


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
) -> list[DailyUtilization]:
    p = params.state_space
    state = LowMidHighRange(low=p.initial_low, mid=p.initial_mid, high=p.initial_high)
    clear = [o for o in passes if o.is_clear and o.heat_score is not None]
    hot_nights = [v for v in detections if v.frp_mw >= p.viirs_min_frp_mw]
    out: list[DailyUtilization] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        s2 = latest_fresh(clear, day, p.staleness_days_max)
        viirs = latest_fresh(hot_nights, day, p.staleness_days_max)
        signal = so2_signals.get(day)
        usable = signal is not None and signal.delta is not None and ref_delta is not None
        state, operator = step_state(
            state,
            s2.heat_score if s2 else None,
            viirs is not None,
            so2_firing_score(signal.delta, ref_delta) if usable else None,
            p,
        )
        out.append(
            DailyUtilization(
                site_id=site_id,
                event_time_utc=end_of_utc_day(day),
                knowledge_time_utc=end_of_utc_day(day),
                source_attribution=source_attribution,
                day=day,
                utilization=state,
                operator=operator,
                pit_safe=signal.pit_safe if operator == "SO2_DOWNWIND" else True,
            )
        )
    return out


# ---- quarterly, equity-weighted --------------------------------------------
def quarter_label(day: date) -> str:
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def _mean_range(ranges: Sequence[LowMidHighRange], weights: Sequence[float]) -> LowMidHighRange:
    n = len(ranges)
    return LowMidHighRange(
        low=sum(r.low * w for r, w in zip(ranges, weights)) / n,
        mid=sum(r.mid * w for r, w in zip(ranges, weights)) / n,
        high=sum(r.high * w for r, w in zip(ranges, weights)) / n,
    )


def aggregate_quarterly(
    daily: Sequence[DailyUtilization], schedule: list[EquityPeriod]
) -> list[QuarterlySignal]:
    """Average each quarter's observed days, applying the equity share in force each day."""
    by_quarter: dict[str, list[DailyUtilization]] = {}
    for d in daily:
        by_quarter.setdefault(quarter_label(d.day), []).append(d)
    out = []
    for quarter, days in by_quarter.items():
        ranges = [d.utilization for d in days]
        shares = [resolve_equity_share(schedule, d.day) for d in days]
        out.append(
            QuarterlySignal(
                site_id=days[0].site_id,
                event_time_utc=days[-1].event_time_utc,
                knowledge_time_utc=days[-1].knowledge_time_utc,
                source_attribution=days[0].source_attribution,
                quarter=quarter,
                days=len(days),
                utilization=_mean_range(ranges, [1.0] * len(days)),
                equity_weighted_utilization=_mean_range(ranges, shares),
                operator_days=dict(Counter(d.operator for d in days)),
                pit_safe=all(d.pit_safe for d in days),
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
