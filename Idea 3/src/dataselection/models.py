"""Pydantic v2 data contracts. Money is USD; rates and shares are decimals."""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HeightSourceTier = Literal["PC_3DEP_HAG_COG", "AWS_3DEP_EPT", "USA_STRUCTURES_HEIGHT_FALLBACK"]


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LowMidHighRange(StrictModel):
    """A numeric range: ``low <= mid <= high``. Ordering is numeric, not bad-to-good."""

    low: float
    mid: float
    high: float

    @model_validator(mode="after")
    def _check(self) -> LowMidHighRange:
        if not all(math.isfinite(v) for v in (self.low, self.mid, self.high)):
            raise ValueError("range values must be finite")
        if not self.low <= self.mid <= self.high:
            raise ValueError(f"expected low <= mid <= high, got {self.low}, {self.mid}, {self.high}")
        return self

    @classmethod
    def from_values(cls, values: Iterable[float]) -> LowMidHighRange:
        low, mid, high = sorted(float(v) for v in values)
        return cls(low=low, mid=mid, high=high)

    def scaled(self, factor: float) -> LowMidHighRange:
        return LowMidHighRange.from_values(v * factor for v in (self.low, self.mid, self.high))


class Provenance(StrictModel):
    source_attribution: list[str] = Field(min_length=1)
    generated_at_utc: str = Field(default_factory=utc_now_iso, min_length=1)


class WarehouseCandidate(Provenance):
    structure_id: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    footprint_sqft: float = Field(gt=0)
    nearest_ixp_id: str
    ixp_distance_km: float = Field(ge=0)
    feeder_id: str
    load_hc_mw: float = Field(ge=0)
    feeder_distance_m: float = Field(ge=0)
    ndsm_p95_m: float
    roof_flatness_std_m: float = Field(ge=0)
    height_source_tier: HeightSourceTier
    fema_flood_zone: str
    seismic_pga_g: float = Field(ge=0)
    downwind_school_count_305m: int = Field(default=0, ge=0)
    downwind_hospital_count_305m: int = Field(default=0, ge=0)
    # Supporting diligence detail
    radius_school_count_305m: int = Field(default=0, ge=0)
    radius_hospital_count_305m: int = Field(default=0, ge=0)
    nearest_ixp_name: str = ""
    feeder_name: str = ""
    occupancy: str = ""
    place: str = ""
    section_load_mw: float | None = None
    feeder_load_mw: float | None = None
    bank_load_mw: float | None = None
    bank_id: str = ""
    queued_load_mw: float | None = None
    lica_analysis_date: str = ""
    limiting_criteria: str = ""
    ndsm_p50_m: float | None = None
    height_uncertainty_m: float = Field(default=0.5, ge=0)
    height_source_detail: str = ""
    warnings: list[str] = Field(default_factory=list)


class ThermalPueProfile(StrictModel):
    station_id: str
    hours_used: int = Field(gt=0)
    uhi_delta_c: LowMidHighRange
    annual_avg_pue: LowMidHighRange
    peak_pue: LowMidHighRange
    billable_it_mw_avg: LowMidHighRange
    billable_it_mw_peak: LowMidHighRange


class DieselAirRisk(StrictModel):
    rule_jurisdiction: str
    triggered_305m_buffer: bool
    trigger_reasons: list[str] = Field(default_factory=list)
    background_pm25_ug_m3: float | None
    added_delay_months: LowMidHighRange
    tier4_dpf_scr_capex_usd: LowMidHighRange
    seismic_capex_usd: LowMidHighRange


class DemandCharge(StrictModel):
    name: str
    usd_per_kw_month: float = Field(ge=0)
    bess_shaveable: bool = False
    min_billed_share_of_contract: float = Field(default=0.0, ge=0, le=1)
    billed_share: float = Field(default=1.0, ge=0, le=1)


class EnergyCharge(StrictModel):
    period: str
    usd_per_kwh: float = Field(ge=0, lt=5)
    hour_share: float = Field(ge=0, le=1)


class TariffSeason(StrictModel):
    name: str
    months: list[int]
    demand_charges: list[DemandCharge]
    energy_charges: list[EnergyCharge]

    @field_validator("energy_charges")
    @classmethod
    def _shares_sum_to_one(cls, v: list[EnergyCharge]) -> list[EnergyCharge]:
        if not math.isclose(sum(c.hour_share for c in v), 1.0, abs_tol=1e-6):
            raise ValueError("energy hour_share values must sum to 1.0")
        return v


class Tariff(StrictModel):
    tariff_id: str
    utility: str
    voltage_class: str
    min_mw: float
    max_mw: float
    effective_date: str
    verification_status: str
    source: str
    customer_charge_usd_per_month: float = Field(ge=0)
    bess_discharge_window_hours: float = Field(gt=0)
    contract_years: int = Field(default=0, ge=0)
    collateral_usd_per_mw: float = Field(default=0.0, ge=0)
    seasons: list[TariffSeason]

    @model_validator(mode="after")
    def _months_cover_year(self) -> Tariff:
        if sorted(m for s in self.seasons for m in s.months) != list(range(1, 13)):
            raise ValueError("tariff seasons must cover each calendar month exactly once")
        return self


class BessConfig(StrictModel):
    itc_rate_base: float = Field(ge=0, le=1)
    itc_rate_energy_community: float = Field(ge=0, le=1)
    itc_monetization_month: int = Field(ge=0)
    itc_transfer_price: LowMidHighRange
    bess_mw_per_site_mw: float = Field(ge=0)
    duration_hours: float = Field(gt=0)
    usable_depth: float = Field(gt=0, le=1)
    round_trip_efficiency: float = Field(gt=0, le=1)
    capex_usd_per_kwh: LowMidHighRange
    owner_share_of_savings: LowMidHighRange
    source: str
    compliance_flags: list[str] = Field(default_factory=list)


class FinanceAssumptions(StrictModel):
    operating_months: int = Field(ge=12)
    build_months: LowMidHighRange
    control_delay_months: int = Field(gt=0)
    control_upgrade_usd: LowMidHighRange
    rent_usd_per_kw_month: LowMidHighRange
    occupancy: LowMidHighRange
    lease_up_months: LowMidHighRange
    rent_escalator: LowMidHighRange
    it_load_factor: float = Field(gt=0, le=1)
    power_cost_recovery_share: LowMidHighRange
    utility_escalator: LowMidHighRange
    opex_usd_per_kw_month: LowMidHighRange
    opex_escalator: float
    property_tax_insurance_rate: float = Field(ge=0, lt=1)
    conversion_capex_usd_per_mw_it: LowMidHighRange
    acquisition_usd_per_sqft: LowMidHighRange
    include_terminal_value: bool = True
    exit_cap_rate: LowMidHighRange
    selling_cost_share: float = Field(ge=0, lt=1)
    discount_rate: LowMidHighRange
    energy_community: bool = False


class UnderwritingResult(Provenance):
    site_id: str
    tariff_id: str
    power_mw: float = Field(gt=0)
    billable_it_mw: LowMidHighRange
    total_capex_usd: LowMidHighRange
    bess_itc_usd: LowMidHighRange
    speed_to_market_npv_delta_usd: LowMidHighRange
    project_irr: LowMidHighRange
    project_npv_usd: LowMidHighRange
    annual_utility_bill_usd: LowMidHighRange
    bess_annual_savings_usd: LowMidHighRange
    months_to_energization: LowMidHighRange
    as_of_utc: str = Field(min_length=1)
    warnings: list[str] = Field(default_factory=list)
