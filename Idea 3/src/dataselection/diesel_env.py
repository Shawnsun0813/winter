"""Layer 5: backup-diesel air-permit redline and high-PGA seismic CapEx."""

from __future__ import annotations

from dataselection.models import DieselAirRisk, LowMidHighRange, StrictModel

ZERO = LowMidHighRange(low=0.0, mid=0.0, high=0.0)


class DieselSeismicRules(StrictModel):
    receptor_radius_m: float
    pm25_threshold_ug_m3: float
    pm25_radius_m: float
    added_delay_months: LowMidHighRange
    tier4_capex_usd: LowMidHighRange
    high_pga_threshold_g: float
    seismic_usd_per_sqft: LowMidHighRange


def seismic_capex_usd(footprint_sqft: float, pga_g: float, rules: DieselSeismicRules) -> LowMidHighRange:
    return rules.seismic_usd_per_sqft.scaled(footprint_sqft) if pga_g >= rules.high_pga_threshold_g else ZERO


def assess_diesel_risk(
    rule_jurisdiction: str,
    schools_in_radius: int,
    hospitals_in_radius: int,
    background_pm25_ug_m3: float | None,
    pm25_monitor_distance_m: float | None,
    footprint_sqft: float,
    pga_g: float,
    rules: DieselSeismicRules,
) -> DieselAirRisk:
    """Any school/hospital inside the radius trips the redline, in every wind direction."""
    r = f"{rules.receptor_radius_m:.0f} m"
    reasons = []
    if schools_in_radius > 0:
        reasons.append(f"{schools_in_radius} K-12 school(s) within {r}")
    if hospitals_in_radius > 0:
        reasons.append(f"{hospitals_in_radius} hospital(s) within {r}")
    if (
        background_pm25_ug_m3 is not None
        and pm25_monitor_distance_m is not None
        and background_pm25_ug_m3 >= rules.pm25_threshold_ug_m3
        and pm25_monitor_distance_m <= rules.pm25_radius_m
    ):
        reasons.append(f"background PM2.5 {background_pm25_ug_m3:.1f} ug/m3 within {rules.pm25_radius_m:.0f} m")
    hit = bool(reasons)
    return DieselAirRisk(
        rule_jurisdiction=rule_jurisdiction,
        triggered_305m_buffer=hit,
        trigger_reasons=reasons,
        background_pm25_ug_m3=background_pm25_ug_m3,
        added_delay_months=rules.added_delay_months if hit else ZERO,
        tier4_dpf_scr_capex_usd=rules.tier4_capex_usd if hit else ZERO,
        seismic_capex_usd=seismic_capex_usd(footprint_sqft, pga_g, rules),
    )
