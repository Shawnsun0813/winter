"""Deterministic path from permit stage to cash-rent quarter and landlord TI IRR.

No regression is fitted here. Every duration comes from the bands in config/sno_finance.yaml.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

import numpy_financial as npf
import yaml
from pydantic import BaseModel, Field

from reit_sno.models import LowMidHighRange, PermitRecord, PermitStage, TiTier

logger = logging.getLogger(__name__)

DAYS_PER_MONTH = 365.25 / 12
GAAP_NOTE = (
    "Cash base rent only. GAAP straight-line rent under ASC 842 can start at possession, "
    "before cash is paid, and is not modelled here."
)


class SpendProxy(BaseModel):
    mep_rough: float = Field(gt=0, le=1)
    permit_issued: float = Field(gt=0, le=1)


class FinanceConfig(BaseModel):
    stage_remaining_days: dict[TiTier, dict[PermitStage, tuple[float, float, float]]]
    free_rent_days: int = Field(ge=0)
    irr_horizon_months: int = Field(gt=0)
    vacant_carry_usd_per_sqft_yr: float = Field(ge=0)
    default_box_sqft_for_carry: float = Field(gt=0)
    spend_proxy: SpendProxy
    trade_permit_settle_days: int = Field(ge=0)


class StageResult(BaseModel):
    stage: PermitStage
    basis: str
    permit_id: str | None = None
    permit_issued_date: date | None = None


def load_finance(path: Path) -> FinanceConfig:
    return FinanceConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def quarter_label(day: date) -> str:
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def quarter_end(label: str) -> date:
    """Last day of a quarter written as '2027Q2' or, as UE prints it, '2Q27'."""
    text = label.strip().upper()
    if len(text) == 6 and text[4] == "Q":
        year, quarter = int(text[:4]), int(text[5])
    elif len(text) == 4 and text[1] == "Q":
        year, quarter = 2000 + int(text[2:]), int(text[0])
    else:
        raise ValueError(f"unrecognised quarter label: {label!r}")
    if not 1 <= quarter <= 4:
        raise ValueError(f"quarter out of range: {label!r}")
    first_of_next = date(year + quarter // 4, quarter * 3 % 12 + 1, 1)
    return first_of_next - timedelta(days=1)


def derive_stage(permits: Iterable[PermitRecord], as_of: date, config: FinanceConfig) -> StageResult:
    """Furthest milestone reached by one box's permits. Sign permits never advance the stage.

    Cities publish permit issuance, not rough-in inspections, so MEP_ROUGH is inferred. It is held back
    when the trade permits are brand new, or when a building permit was issued after all of them.
    """
    usable = [p for p in permits if p.is_valid and p.kind != "SIGN" and p.issue_date is not None]
    if not usable:
        return StageResult(stage="NOT_FILED", basis="no construction permit matched to this box")

    live = [p for p in usable if p.status != "EXPIRED_OR_CANCELLED"]
    if not live:
        last = max(usable, key=lambda p: (p.issue_date, p.permit_id))
        return StageResult(
            stage="EXPIRED_OR_CANCELLED",
            basis="every matched permit is expired or cancelled",
            permit_id=last.permit_id,
            permit_issued_date=last.issue_date,
        )

    work = [p for p in live if p.kind != "TCO_OR_CO"]
    # Same-day permits are common: the building permit leads, then the lowest number, whatever order the city sends.
    first = min(work or live, key=lambda p: (p.issue_date, p.kind != "BUILDING", p.permit_id))
    anchor = {"permit_id": first.permit_id, "permit_issued_date": first.issue_date}
    if any(p.kind == "TCO_OR_CO" and p.issue_date >= first.issue_date for p in live):
        return StageResult(stage="TCO_OR_CO", basis="TCO or CO issued after the first permit", **anchor)

    mep = [p for p in work if p.kind == "MEP"]
    if mep and all(p.status == "FINAL" for p in mep):
        return StageResult(stage="MEP_FINAL", basis=f"all {len(mep)} trade permits finaled", **anchor)
    building = [p.issue_date for p in work if p.kind == "BUILDING"]
    if mep and building and max(building) > max(p.issue_date for p in mep):
        return StageResult(
            stage="PERMIT_ISSUED", basis="a building permit was issued after every trade permit", **anchor
        )
    if mep and (as_of - min(p.issue_date for p in mep)).days < config.trade_permit_settle_days:
        return StageResult(stage="PERMIT_ISSUED", basis="trade permits only just issued", **anchor)
    if mep:
        done = sum(p.status == "FINAL" for p in mep)
        return StageResult(
            stage="MEP_ROUGH", basis=f"trade permits issued, {done} of {len(mep)} finaled", **anchor
        )
    return StageResult(stage="PERMIT_ISSUED", basis="building permit issued, no trade permit yet", **anchor)


def stage_from_spend(incurred_usd: float, estimated_usd: float, config: FinanceConfig) -> StageResult:
    """Fallback when no permit is matched: read the stage from the disclosed share of cost spent."""
    if estimated_usd <= 0:
        raise ValueError("estimated_usd must be positive")
    share = incurred_usd / estimated_usd
    if share >= config.spend_proxy.mep_rough:
        stage: PermitStage = "MEP_ROUGH"
    elif share >= config.spend_proxy.permit_issued:
        stage = "PERMIT_ISSUED"
    else:
        stage = "NOT_FILED"
    return StageResult(stage=stage, basis=f"DISCLOSED_SPEND_PROXY: {share:.2f} of project cost spent")


def remaining_days(
    tier: TiTier, stage: PermitStage, config: FinanceConfig, p1_delay_days: float = 0.0
) -> LowMidHighRange:
    low, mid, high = config.stage_remaining_days[tier][stage]
    delay = 0.0 if stage == "TCO_OR_CO" else max(p1_delay_days, 0.0)
    return LowMidHighRange(low=low + delay, mid=mid + delay, high=high + delay)


def roll_forward(remaining: LowMidHighRange, days_since_evidence: int) -> LowMidHighRange:
    """Move a band dated on older evidence to today. It never drops below zero days."""
    return LowMidHighRange(**{k: max(v - days_since_evidence, 0.0) for k, v in remaining.model_dump().items()})


def cash_rent_dates(as_of: date, remaining: LowMidHighRange, free_rent_days: int) -> tuple[date, date, date]:
    return tuple(
        as_of + timedelta(days=math.ceil(days) + free_rent_days)
        for days in (remaining.low, remaining.mid, remaining.high)
    )


def slippage_days(cash_dates: tuple[date, date, date], management_target: str) -> LowMidHighRange:
    """Days after the end of management's target quarter. Negative means early."""
    target = quarter_end(management_target)
    low, mid, high = ((day - target).days for day in cash_dates)
    return LowMidHighRange(low=low, mid=mid, high=high)


def ti_cash_flows(
    ti_capex_usd: float,
    annual_cash_rent_usd: float,
    vacant_carry_usd_per_mo: float,
    days_to_cash_rent: float,
    horizon_months: int,
) -> list[float]:
    """Capex today, then carry until rent starts, then rent until the horizon."""
    dark_months = min(math.ceil(days_to_cash_rent / DAYS_PER_MONTH), horizon_months)
    return (
        [-ti_capex_usd]
        + [-vacant_carry_usd_per_mo] * dark_months
        + [annual_cash_rent_usd / 12.0] * (horizon_months - dark_months)
    )


def annual_irr(cash_flows: list[float]) -> float:
    """Annualised IRR. Returns -1.0 (total loss) when the flows never turn positive."""
    if not any(flow > 0 for flow in cash_flows):
        logger.warning("no positive cash flow inside the horizon; IRR reported as -1.0")
        return -1.0
    monthly = float(npf.irr(cash_flows))
    if not math.isfinite(monthly):
        logger.warning("IRR did not converge; reported as -1.0")
        return -1.0
    return (1.0 + monthly) ** 12 - 1.0


def landlord_ti_irr(
    ti_capex_usd: float,
    annual_cash_rent_usd: float,
    vacant_carry_usd_per_mo: float,
    remaining: LowMidHighRange,
    config: FinanceConfig,
) -> LowMidHighRange:
    """Slowest delivery gives the low IRR, fastest delivery gives the high IRR."""
    if ti_capex_usd <= 0:
        raise ValueError("ti_capex_usd must be positive")
    low, mid, high = (
        annual_irr(
            ti_cash_flows(
                ti_capex_usd,
                annual_cash_rent_usd,
                vacant_carry_usd_per_mo,
                days + config.free_rent_days,
                config.irr_horizon_months,
            )
        )
        for days in (remaining.high, remaining.mid, remaining.low)
    )
    return LowMidHighRange(low=low, mid=mid, high=high)
