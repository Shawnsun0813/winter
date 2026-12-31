"""Layer 4: hourly psychrometric PUE(t) and billable IT power."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from pydantic import Field

from dataselection.models import LowMidHighRange, StrictModel, ThermalPueProfile


class PueCurve(StrictModel):
    free_cooling_max_c: float
    free_cooling_floor_c: float
    mechanical_min_c: float
    mechanical_full_c: float
    pue_free: tuple[float, float]
    pue_transition: tuple[float, float]
    pue_mechanical: tuple[float, float]
    wet_bulb_dry_c: float
    wet_bulb_humid_c: float
    dry_air_relief: float = Field(ge=0, le=1)


def wet_bulb_stull_c(t_db_c: np.ndarray, rh_pct: np.ndarray) -> np.ndarray:
    """Stull (2011) wet-bulb approximation. T in deg C, RH in percent."""
    t = np.asarray(t_db_c, float)
    rh = np.clip(np.asarray(rh_pct, float), 5.0, 99.0)
    return (
        t * np.arctan(0.151977 * np.sqrt(rh + 8.313659))
        + np.arctan(t + rh)
        - np.arctan(rh - 1.676331)
        + 0.00391838 * rh**1.5 * np.arctan(0.023101 * rh)
        - 4.686035
    )


def pue_hourly(t_eff_c: np.ndarray, t_wb_c: np.ndarray, curve: PueCurve) -> np.ndarray:
    """Piecewise PUE: economizer -> evaporative/hybrid -> mechanical chiller."""
    t, wb = np.asarray(t_eff_c, float), np.asarray(t_wb_c, float)

    def ramp(v: np.ndarray, lo: float, hi: float) -> np.ndarray:
        return np.clip((v - lo) / (hi - lo), 0.0, 1.0)

    def lerp(band: tuple[float, float], x: np.ndarray) -> np.ndarray:
        return band[0] + (band[1] - band[0]) * x

    free = lerp(curve.pue_free, ramp(t, curve.free_cooling_floor_c, curve.free_cooling_max_c))
    humidity = ramp(wb, curve.wet_bulb_dry_c, curve.wet_bulb_humid_c)
    # Dry air lets evaporative cooling remove up to `dry_air_relief` of the transition penalty.
    x = ramp(t, curve.free_cooling_max_c, curve.mechanical_min_c) * (1.0 - curve.dry_air_relief * (1.0 - humidity))
    mech = lerp(curve.pue_mechanical, ramp(t, curve.mechanical_min_c, curve.mechanical_full_c))
    return np.where(
        t <= curve.free_cooling_max_c, free, np.where(t >= curve.mechanical_min_c, mech, lerp(curve.pue_transition, x))
    )


def build_profile(
    station_id: str,
    t_db_c: Sequence[float],
    rh_pct: Sequence[float],
    feeder_mw: float,
    uhi_delta_c: LowMidHighRange,
    curve: PueCurve,
    peak_percentile: float = 99.6,
) -> ThermalPueProfile:
    """P_IT,billable(t) = P_feeder / PUE(T_db + dT_UHI, T_wb), summarised over all valid hours."""
    if feeder_mw <= 0:
        raise ValueError("feeder_mw must be positive")
    t, rh = np.asarray(t_db_c, float), np.asarray(rh_pct, float)
    ok = np.isfinite(t) & np.isfinite(rh)
    if not ok.any():
        raise ValueError(f"no valid weather hours for station {station_id}")
    t, rh = t[ok], rh[ok]
    wb = wet_bulb_stull_c(t, rh)
    avg_pue, peak_pue, avg_it, peak_it = [], [], [], []
    for delta in (uhi_delta_c.low, uhi_delta_c.mid, uhi_delta_c.high):
        pue = pue_hourly(t + delta, wb, curve)
        peak = float(np.percentile(pue, peak_percentile))
        avg_pue.append(float(pue.mean()))
        peak_pue.append(peak)
        avg_it.append(float((feeder_mw / pue).mean()))
        peak_it.append(feeder_mw / peak)
    return ThermalPueProfile(
        station_id=station_id,
        hours_used=int(ok.sum()),
        uhi_delta_c=uhi_delta_c,
        annual_avg_pue=LowMidHighRange.from_values(avg_pue),
        peak_pue=LowMidHighRange.from_values(peak_pue),
        billable_it_mw_avg=LowMidHighRange.from_values(avg_it),
        billable_it_mw_peak=LowMidHighRange.from_values(peak_it),
    )
