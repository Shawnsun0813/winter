"""Shared Pydantic v2 contracts: ranges, equity schedules, bitemporal observations."""
from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RANGE_TOL = 1e-9

ObservabilityTier = Literal[
    "TIER_1_SWIR_CLEAR", "TIER_2_SO2_AUGMENTED", "TIER_3_DARK_ENCLOSED_BLINDSPOT"
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LowMidHighRange(BaseModel):
    """An estimate with uncertainty: low <= mid <= high, all finite."""

    model_config = ConfigDict(frozen=True)
    low: float
    mid: float
    high: float

    @model_validator(mode="after")
    def _ordered_and_finite(self) -> "LowMidHighRange":
        if not all(math.isfinite(v) for v in (self.low, self.mid, self.high)):
            raise ValueError("low, mid and high must be finite")
        if self.low > self.mid + RANGE_TOL or self.mid > self.high + RANGE_TOL:
            raise ValueError(f"need low <= mid <= high, got {self.low}, {self.mid}, {self.high}")
        return self


class EquityPeriod(BaseModel):
    model_config = ConfigDict(frozen=True)
    effective_from: date
    effective_to: date | None = None
    equity_share: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _dates_ordered(self) -> "EquityPeriod":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to is before effective_from")
        return self


def resolve_equity_share(schedule: list[EquityPeriod], on_date: date) -> float:
    """Equity share in force on a date. Raises if no period, or more than one, covers it."""
    hits = [
        p.equity_share
        for p in schedule
        if p.effective_from <= on_date and (p.effective_to is None or on_date <= p.effective_to)
    ]
    if len(hits) != 1:
        raise ValueError(f"{len(hits)} equity periods cover {on_date}; expected exactly 1")
    return hits[0]


class SensorObservationBase(BaseModel):
    """Every observation says when it happened and when it could have been known."""

    site_id: str
    event_time_utc: datetime
    knowledge_time_utc: datetime
    generated_at_utc: datetime = Field(default_factory=utc_now)
    source_attribution: str = Field(min_length=1)
    is_valid: bool = True
    warnings: list[str] = Field(default_factory=list)

    @field_validator("event_time_utc", "knowledge_time_utc", "generated_at_utc")
    @classmethod
    def _timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def _known_after_event(self) -> "SensorObservationBase":
        if self.knowledge_time_utc < self.event_time_utc:
            raise ValueError("knowledge_time_utc is before event_time_utc")
        return self


class DailyUtilization(SensorObservationBase):
    """A1 contract: one day of the Kalman filter for one furnace or smelter."""

    day: date
    utilization: LowMidHighRange
    z_mean: float = Field(ge=0.0, le=1.0)
    z_var: float = Field(ge=0.0)
    z_var_predicted: float = Field(ge=0.0)  # before today's readings, so narrowing can be checked
    kalman_gain: float = Field(ge=0.0, le=1.0)  # share of the predicted variance removed today; 0 = nothing observed
    statutory_anchor_flag: bool = False
    sensors_used: tuple[str, ...] = ()
    pit_safe: bool = True


class QuarterlySignal(SensorObservationBase):
    """A1 contract: one furnace or smelter, one quarter."""

    quarter: str
    days: int
    utilization: LowMidHighRange
    equity_weighted_utilization: LowMidHighRange
    nameplate_capacity_tpy: float = Field(gt=0.0)
    equity_production_tonnes: LowMidHighRange
    equity_capacity_tonnes: float = Field(ge=0.0)
    issuer_ticker: str | None = None
    sensor_days: dict[str, int]
    observed_day_share: float = Field(ge=0.0, le=1.0)
    pit_safe: bool


class IssuerQuarter(SensorObservationBase):
    """A1 contract: one listed issuer, one quarter, all its covered units added up."""

    issuer_ticker: str
    quarter: str
    product: str
    days: int
    units: list[str]
    nameplate_capacity_tpy: float = Field(gt=0.0)
    equity_production_tonnes: LowMidHighRange
    equity_capacity_tonnes: float = Field(gt=0.0)
    equity_weighted_utilization: LowMidHighRange
    observed_day_share: float = Field(ge=0.0, le=1.0)
    pit_safe: bool


class AdsbDailyFlow(SensorObservationBase):
    """P1 contract: one day of terrestrial ADS-B flights at one hub."""

    flight_date: date
    test_flights: LowMidHighRange
    delivery_departures: LowMidHighRange


class SarPassZScore(SensorObservationBase):
    """P1 contract: one Sentinel-1 pass, scored against its own orbit history."""

    orbit_state: Literal["ascending", "descending"]
    relative_orbit: int
    enl: float = Field(gt=0.0)
    gamma0_vv_db: LowMidHighRange
    z_score: LowMidHighRange | None = None


class DualSeriesA2Output(BaseModel):
    """ADS-B flow and SAR stock stay separate. There is deliberately no merged field."""

    model_config = ConfigDict(extra="forbid")
    adsb_flow_series: list[AdsbDailyFlow] = Field(default_factory=list)
    sar_stock_series: list[SarPassZScore] = Field(default_factory=list)
