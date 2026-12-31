"""Deterministic monthly DCF: tariff bill, BESS Sec. 48E, speed-to-market control, IRR / NPV.

Pre-tax and unlevered. Three internally consistent cases (downside / base / upside) are run; reported
ranges are the numeric low / mid / high of the three results.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import numpy_financial as npf

from dataselection.models import (
    BessConfig,
    DieselAirRisk,
    FinanceAssumptions,
    LowMidHighRange,
    Tariff,
    TariffSeason,
    ThermalPueProfile,
    UnderwritingResult,
)

logger = logging.getLogger(__name__)

HOURS_PER_MONTH = 730.0
IRR_UNDEFINED = -1.0  # total loss: no discount rate recovers the outlay


def check_tariff_route(tariff: Tariff, power_mw: float) -> None:
    if not tariff.min_mw <= power_mw <= tariff.max_mw:
        raise ValueError(f"{tariff.tariff_id} covers {tariff.min_mw}-{tariff.max_mw} MW, not {power_mw} MW")


def season_for(tariff: Tariff, month: int) -> TariffSeason:
    return next(s for s in tariff.seasons if month in s.months)


def monthly_bill_usd(tariff: Tariff, month: int, contract_mw: float, demand_mw: float, load_factor: float) -> float:
    """Utility bill for one calendar month, including any contract minimum-demand ratchet."""
    season = season_for(tariff, month)
    demand = sum(
        max(demand_mw, c.min_billed_share_of_contract * contract_mw) * 1000.0 * c.billed_share * c.usd_per_kw_month
        for c in season.demand_charges
    )
    kwh = demand_mw * 1000.0 * load_factor * HOURS_PER_MONTH
    energy = sum(kwh * c.hour_share * c.usd_per_kwh for c in season.energy_charges)
    return tariff.customer_charge_usd_per_month + demand + energy


@dataclass(frozen=True)
class BessSize:
    mw: float
    mwh: float


def size_bess(power_mw: float, cfg: BessConfig) -> BessSize:
    mw = power_mw * cfg.bess_mw_per_site_mw
    return BessSize(mw=mw, mwh=mw * cfg.duration_hours)


def bess_monthly_savings_usd(
    tariff: Tariff, month: int, contract_mw: float, demand_mw: float, size: BessSize, cfg: BessConfig
) -> float:
    """Demand shaved across the whole peak window (never below a ratchet floor) plus daily energy shifting."""
    season = season_for(tariff, month)
    usable_mwh = size.mwh * cfg.usable_depth
    shave_mw = min(size.mw, usable_mwh / tariff.bess_discharge_window_hours, demand_mw)
    demand = sum(
        max(0.0, demand_mw - max(demand_mw - shave_mw, c.min_billed_share_of_contract * contract_mw))
        * 1000.0 * c.billed_share * c.usd_per_kw_month
        for c in season.demand_charges
        if c.bess_shaveable
    )
    rates = [c.usd_per_kwh for c in season.energy_charges]
    spread = max(0.0, max(rates) - min(rates) / cfg.round_trip_efficiency)
    return demand + usable_mwh * 1000.0 * (HOURS_PER_MONTH / 24.0) * spread


@dataclass(frozen=True)
class Case:
    """One coherent scenario. ``good`` picks the favourable end of each range."""

    name: str
    good: str  # "low" for downside, "mid" for base, "high" for upside

    def up(self, r: LowMidHighRange) -> float:
        """Range where a higher number helps returns."""
        return getattr(r, self.good)

    def down(self, r: LowMidHighRange) -> float:
        """Range where a higher number hurts returns."""
        return getattr(r, {"low": "high", "mid": "mid", "high": "low"}[self.good])


CASES = (Case("downside", "low"), Case("base", "mid"), Case("upside", "high"))


@dataclass
class CaseResult:
    cashflow: np.ndarray
    capex_usd: float
    itc_usd: float
    cod_month: int
    year1_bill_usd: float
    year1_bess_savings_usd: float
    npv_usd: float

    @cached_property
    def irr(self) -> float:
        """Solved on first use: the root search is slow and the grid-constrained control only needs NPV."""
        return irr_annual(self.cashflow)


def irr_annual(cashflow: np.ndarray) -> float:
    """Annualised IRR from monthly flows via numpy_financial.irr()."""
    monthly = npf.irr(cashflow)
    if not math.isfinite(monthly):
        return IRR_UNDEFINED
    return float((1.0 + monthly) ** 12 - 1.0)


def npv_usd(cashflow: np.ndarray, annual_rate: float) -> float:
    return float(npf.npv((1.0 + annual_rate) ** (1.0 / 12.0) - 1.0, cashflow))


def billable_for_case(thermal: ThermalPueProfile, case: Case) -> float:
    """Downside leases only what survives the hottest design hour; base/upside let BESS bridge those hours."""
    if case.good == "low":
        return thermal.billable_it_mw_peak.low
    return case.up(thermal.billable_it_mw_avg)


def run_case(
    case: Case,
    power_mw: float,
    footprint_sqft: float,
    thermal: ThermalPueProfile,
    diesel: DieselAirRisk,
    tariff: Tariff,
    bess: BessConfig,
    fin: FinanceAssumptions,
    start_month: int = 1,
    grid_constrained_control: bool = False,
) -> CaseResult:
    it_kw = billable_for_case(thermal, case) * 1000.0
    size = size_bess(power_mw, bess)
    bess_capex = size.mwh * 1000.0 * case.down(bess.capex_usd_per_kwh)
    itc_rate = bess.itc_rate_energy_community if fin.energy_community else bess.itc_rate_base
    itc = bess_capex * itc_rate

    acquisition = footprint_sqft * case.down(fin.acquisition_usd_per_sqft)
    construction = (
        it_kw / 1000.0 * case.down(fin.conversion_capex_usd_per_mw_it)
        + bess_capex
        + case.down(diesel.seismic_capex_usd)
        + case.down(diesel.tier4_dpf_scr_capex_usd)
    )
    build = int(round(case.down(fin.build_months)))
    if grid_constrained_control:
        # Substation queue; air permitting runs in parallel inside it.
        cod = max(fin.control_delay_months, build + int(round(case.down(diesel.added_delay_months))))
        upgrade = case.down(fin.control_upgrade_usd)
    else:
        cod = build + int(round(case.down(diesel.added_delay_months)))
        upgrade = 0.0

    n = cod + fin.operating_months
    cf = np.zeros(n)
    cf[0] -= acquisition
    cf[:cod] -= acquisition * fin.property_tax_insurance_rate / 12.0 + upgrade / cod
    cf[cod - build : cod] -= construction / build
    cf[max(bess.itc_monetization_month, cod)] += itc * case.up(bess.itc_transfer_price)

    occ_target, ramp = case.up(fin.occupancy), max(1.0, case.down(fin.lease_up_months))
    tax_month = (acquisition + construction + upgrade) * fin.property_tax_insurance_rate / 12.0
    bills, savings, noi = np.zeros(fin.operating_months), np.zeros(fin.operating_months), np.zeros(fin.operating_months)
    for m in range(fin.operating_months):
        year = m // 12
        month = (start_month - 1 + cod + m) % 12 + 1
        occ = occ_target * min(1.0, (m + 1) / ramp)
        demand_mw = power_mw * occ
        util_growth = (1.0 + case.down(fin.utility_escalator)) ** year
        bills[m] = monthly_bill_usd(tariff, month, power_mw, demand_mw, fin.it_load_factor) * util_growth
        savings[m] = bess_monthly_savings_usd(tariff, month, power_mw, demand_mw, size, bess) * util_growth
        rent = it_kw * occ * case.up(fin.rent_usd_per_kw_month) * (1.0 + case.up(fin.rent_escalator)) ** year
        opex = it_kw * case.down(fin.opex_usd_per_kw_month) * (1.0 + fin.opex_escalator) ** year
        unrecovered = bills[m] * (1.0 - case.up(fin.power_cost_recovery_share))
        noi[m] = rent - opex - unrecovered - tax_month + savings[m] * case.up(bess.owner_share_of_savings)
    cf[cod:] += noi
    if fin.include_terminal_value:
        cf[-1] += max(0.0, noi[-12:].sum() / case.down(fin.exit_cap_rate) * (1.0 - fin.selling_cost_share))
    return CaseResult(
        cashflow=cf,
        capex_usd=acquisition + construction + upgrade,
        itc_usd=itc,
        cod_month=cod,
        year1_bill_usd=float(bills[:12].sum()),
        year1_bess_savings_usd=float(savings[:12].sum()),
        npv_usd=npv_usd(cf, case.down(fin.discount_rate)),
    )


def underwrite(
    site_id: str,
    power_mw: float,
    footprint_sqft: float,
    thermal: ThermalPueProfile,
    diesel: DieselAirRisk,
    tariff: Tariff,
    bess: BessConfig,
    fin: FinanceAssumptions,
    as_of_utc: str,
    source_attribution: list[str],
    start_month: int = 1,
) -> UnderwritingResult:
    check_tariff_route(tariff, power_mw)
    args = (power_mw, footprint_sqft, thermal, diesel, tariff, bess, fin, start_month)
    edge = [run_case(c, *args) for c in CASES]
    control = [run_case(c, *args, grid_constrained_control=True) for c in CASES]
    warnings = list(bess.compliance_flags)
    if any(r.irr == IRR_UNDEFINED for r in edge):
        warnings.append("IRR_UNDEFINED: at least one case never recovers its outlay; IRR reported as -1.0.")
        logger.warning("%s: IRR undefined in at least one case", site_id)
    if not tariff.verification_status.startswith("VERIFIED_PRIMARY"):
        warnings.append(f"TARIFF_NOT_CURRENT: {tariff.tariff_id} status is {tariff.verification_status}.")
        logger.warning("%s: tariff %s is %s", site_id, tariff.tariff_id, tariff.verification_status)
    tail_months = tariff.contract_years * 12 - fin.operating_months
    if tail_months > 0:
        floor = sum(
            c.min_billed_share_of_contract * power_mw * 1000.0 * c.usd_per_kw_month
            for c in season_for(tariff, 1).demand_charges
        )
        warnings.append(
            f"CONTRACT_TAIL: {tariff.contract_years}-year minimum-demand contract outlasts the model by {tail_months} "
            f"months; unmodelled minimum charges about USD {floor * tail_months:,.0f}, "
            f"collateral up to USD {tariff.collateral_usd_per_mw * power_mw:,.0f}."
        )
    return UnderwritingResult(
        site_id=site_id,
        tariff_id=tariff.tariff_id,
        power_mw=power_mw,
        billable_it_mw=LowMidHighRange.from_values(billable_for_case(thermal, c) for c in CASES),
        total_capex_usd=LowMidHighRange.from_values(r.capex_usd for r in edge),
        bess_itc_usd=LowMidHighRange.from_values(r.itc_usd for r in edge),
        speed_to_market_npv_delta_usd=LowMidHighRange.from_values(
            e.npv_usd - c.npv_usd for e, c in zip(edge, control, strict=True)
        ),
        project_irr=LowMidHighRange.from_values(r.irr for r in edge),
        project_npv_usd=LowMidHighRange.from_values(r.npv_usd for r in edge),
        annual_utility_bill_usd=LowMidHighRange.from_values(r.year1_bill_usd for r in edge),
        bess_annual_savings_usd=LowMidHighRange.from_values(r.year1_bess_savings_usd for r in edge),
        months_to_energization=LowMidHighRange.from_values(r.cod_month for r in edge),
        as_of_utc=as_of_utc,
        source_attribution=source_attribution,
        warnings=warnings,
    )
