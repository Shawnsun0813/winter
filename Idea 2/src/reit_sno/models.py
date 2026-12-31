"""Pydantic v2 data contracts shared by every module."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PermitApiStatus = Literal["OPEN_REST_SOCRATA", "OPEN_REST_ARCGIS", "NO_PUBLIC_REST_PORTAL"]
TiTier = Literal["L1_COSMETIC_SIGN", "L2_MEP_MOD", "L3_BOX_SPLIT_GREASE_HEAVY_MEP"]
PermitStage = Literal[
    "NOT_FILED", "PERMIT_ISSUED", "MEP_ROUGH", "MEP_FINAL", "TCO_OR_CO", "EXPIRED_OR_CANCELLED"
]
PermitKind = Literal["BUILDING", "MEP", "SIGN", "TCO_OR_CO", "OTHER"]
PermitStatus = Literal["OPEN", "FINAL", "EXPIRED_OR_CANCELLED"]


class LowMidHighRange(BaseModel):
    """A bounded estimate. Never report a naked point estimate."""

    model_config = ConfigDict(frozen=True)

    low: float
    mid: float
    high: float

    @model_validator(mode="after")
    def _ordered_and_finite(self) -> LowMidHighRange:
        if not all(math.isfinite(v) for v in (self.low, self.mid, self.high)):
            raise ValueError("low, mid and high must be finite")
        if not self.low <= self.mid <= self.high:
            raise ValueError("expected low <= mid <= high")
        return self


class PropertyRecord(BaseModel):
    """One 10-K Item 2 property. Location fields stay None when no source resolves them."""

    ticker: str
    property_id: str
    property_name: str
    street_address: str | None
    city: str | None
    state: str
    postal_code: str | None
    gla_sqft: float | None
    lat: float | None
    lon: float | None
    county: str | None
    apn_or_bbl: str | None
    permit_api_status: PermitApiStatus
    permit_portal: str | None = None
    permit_api_note: str | None = None
    geocode_method: Literal["CENSUS_BATCH", "CENSUS_SINGLE", "SEED_COORDINATE", "UNRESOLVED"]
    address_source: str | None
    coordinate_source: str | None = None
    census_lat: float | None = None
    census_lon: float | None = None
    census_offset_m: float | None = None
    permit_address_prefixes: list[str] = Field(default_factory=list)
    item2_location: str
    source_attribution: str = Field(min_length=1)
    as_of_utc: datetime
    generated_at_utc: datetime


class PermitRecord(BaseModel):
    """One municipal permit after field mapping and date hygiene."""

    portal: str
    permit_id: str
    project_id: str
    kind: PermitKind
    status: PermitStatus
    raw_type: str
    raw_status: str
    description: str
    address: str
    issue_date: date | None
    completed_date: date | None
    cost_usd: float | None
    lat: float | None
    lon: float | None
    distance_m: float | None = None
    match_basis: Literal["RADIUS", "PARCEL", "RADIUS_AND_PARCEL", "ADDRESS_NO_COORDINATES", "STREET"] | None = None
    property_id: str | None = None
    is_valid: bool = True
    warnings: list[str] = Field(default_factory=list)


class SnoBox(BaseModel):
    """A signed-but-not-open space as the company discloses it."""

    ticker: str
    property_name: str
    project_label: str
    anchor_box_label: str
    vacated_tenant: str | None
    box_sqft: float | None
    estimated_gross_cost_usd: float
    incurred_cost_usd: float
    target_stabilization_quarter: str
    lease_not_commenced_listed: bool
    disclosed_as_of: date
    source_attribution: str


class SnoBoxAuditRow(BaseModel):
    ticker: str
    property_id: str
    anchor_box_label: str
    vacated_tenant: str | None
    box_sqft: float | None
    annual_cash_base_rent_usd: float
    rent_basis: str
    ti_capex_usd: float
    ti_tier: TiTier
    ti_tier_basis: str
    current_stage: PermitStage
    stage_basis: str
    permit_id: str | None
    permit_issued_date: date | None
    days_elapsed: int | None
    band_clock_start: date
    expected_remaining_days: LowMidHighRange
    expected_tco_date_low: date
    expected_tco_date_mid: date
    expected_tco_date_high: date
    expected_cash_rent_quarter: str
    expected_cash_rent_quarter_low: str
    expected_cash_rent_quarter_high: str
    management_target_quarter: str
    cash_rent_slippage_days: LowMidHighRange
    landlord_ti_irr: LowMidHighRange
    gaap_straight_line_note: str
    p1_roof_albedo_step_date: date | None = None
    p1_hail_hit_flag: bool | None = None
    as_of_utc: datetime
    generated_at_utc: datetime
    source_attribution: str = Field(min_length=1)
    warnings: list[str] = Field(default_factory=list)


RoofStatus = Literal[
    "STEP_FOUND", "NO_STEP", "TOO_FEW_PASSES", "PIXELS_NEED_LOGIN", "FAILED",
    "NOT_ELIGIBLE_NEW_PAD", "NOT_ELIGIBLE_SIZE_UNKNOWN", "NOT_ELIGIBLE_TOO_SMALL", "NO_ROOF_OUTLINE",
]


class RoofCheck(BaseModel):
    """P1. Only STEP_FOUND carries a date. Every other status leaves the P0 column empty."""

    status: RoofStatus
    step_date: date | None = None
    passes_listed: int = 0
    passes_used: int = 0
    albedo_first: float | None = None
    albedo_last: float | None = None
    albedo_max: float | None = None
    note: str = ""
    series: list[tuple[date, float]] = Field(default_factory=list)


class WeatherDelay(BaseModel):
    """P1. Observed days, a covariate only. It never moves a P0 date."""

    station_id: str
    station_name: str
    station_km: float
    window_start: date
    window_end: date
    days_observed: int
    heavy_rain_days: int
    freeze_days: int
    disruption_days: int


class HailCheck(BaseModel):
    """P1. False means no large hail was REPORTED nearby, not proof that none fell."""

    hit: bool
    hit_dates: list[date] = Field(default_factory=list)
    max_size_in: float | None = None
    nearest_large_hail_km: float | None = None
