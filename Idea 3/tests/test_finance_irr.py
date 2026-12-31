import numpy as np
import pytest

from dataselection import finance_irr as f
from dataselection.config import Assumptions, load_bess, load_tariff
from dataselection.diesel_env import assess_diesel_risk
from dataselection.models import LowMidHighRange as R
from dataselection.models import ThermalPueProfile

A, BESS = Assumptions(), load_bess()
PGE, GS5 = load_tariff("tariffs_pge_b20.yaml"), load_tariff("tariffs_dominion_gs5.yaml")
SCE = load_tariff("tariffs_sce_tou8.yaml")
BASE = f.CASES[1]


def thermal(mw=10.0):
    return ThermalPueProfile(
        station_id="T", hours_used=8760, uhi_delta_c=R(low=1, mid=2.5, high=4),
        annual_avg_pue=R(low=1.17, mid=1.18, high=1.19), peak_pue=R(low=1.24, mid=1.25, high=1.26),
        billable_it_mw_avg=R(low=mw / 1.19, mid=mw / 1.18, high=mw / 1.17),
        billable_it_mw_peak=R(low=mw / 1.26, mid=mw / 1.25, high=mw / 1.24),
    )


def diesel(schools=0):
    return assess_diesel_risk("BAAQMD", schools, 0, None, None, 80_000, 0.7, A.rules)


def underwrite(mw=10.0, tariff=PGE, schools=0, fin=None):
    return f.underwrite(
        "S1", mw, 80_000, thermal(mw), diesel(schools), tariff, BESS, fin or A.finance, "2026-12-31T00:00:00Z", ["test"]
    )


def test_tariff_routing_is_hard():
    f.check_tariff_route(GS5, 25.0)
    with pytest.raises(ValueError):
        f.check_tariff_route(GS5, 15.0)
    with pytest.raises(ValueError):
        f.check_tariff_route(PGE, 25.0)


def test_b20_july_bill_by_hand():
    # 10 MW flat, load factor 1.0: 7,300,000 kWh
    demand = 10_000 * (43.88 + 9.45 + 34.28)
    energy = 7_300_000 * (0.17322 * 5 + 0.13597 * 4 + 0.10998 * 15) / 24
    assert f.monthly_bill_usd(PGE, 7, 10, 10, 1.0) == pytest.approx(3355.82 + demand + energy, rel=1e-6)


def test_gs5_ratchet_bills_unused_megawatts():
    # 25 MW contract, only 5 MW used: distribution & transmission floor at 85 %, generation at 60 %
    expect = 457.16 + 1000 * (21.25 * (3.148 + 2.371) + 15.0 * 7.246 + 5.0 * 1.397 + 5.0 * 0.1 * 0.461)
    assert f.monthly_bill_usd(GS5, 1, 25, 5, 0.0) == pytest.approx(expect, rel=1e-9)


def test_bess_sizing_matches_plan_reference_block():
    assert f.size_bess(10.0, BESS) == f.BessSize(mw=2.0, mwh=8.0)


def test_bess_savings_by_hand_and_ratchet_floor():
    s = f.bess_monthly_savings_usd(PGE, 7, 10, 10, f.size_bess(10, BESS), BESS)
    shaved_kw = 8000 * 0.90 / 5
    spread = 0.17322 - 0.10998 / 0.86
    assert s == pytest.approx(shaved_kw * 43.88 + 7200 * 365 / 12 * spread, rel=1e-6)
    # At the ratchet floor only the un-ratcheted PJM line can still be shaved.
    size = f.size_bess(25, BESS)
    low = f.bess_monthly_savings_usd(GS5, 1, 25, 10, size, BESS)
    assert low == pytest.approx(size.mwh * 1000 * 0.9 / 12 * 1.397, rel=1e-6)


def test_irr_and_npv_against_closed_form():
    cf = np.zeros(13)
    cf[0], cf[12] = -100.0, 110.0
    assert f.irr_annual(cf) == pytest.approx(0.10, abs=1e-9)
    assert f.npv_usd(cf, 0.10) == pytest.approx(0.0, abs=1e-9)
    assert f.irr_annual(np.array([-1.0, -1.0])) == f.IRR_UNDEFINED


def test_npv_is_zero_at_the_reported_irr():
    r = f.run_case(BASE, 10, 80_000, thermal(), diesel(), PGE, BESS, A.finance)
    assert f.npv_usd(r.cashflow, r.irr) == pytest.approx(0.0, abs=1.0)


def test_school_nearby_delays_and_costs_more():
    clean = f.run_case(BASE, 10, 80_000, thermal(), diesel(), PGE, BESS, A.finance)
    hit = f.run_case(BASE, 10, 80_000, thermal(), diesel(1), PGE, BESS, A.finance)
    assert hit.cod_month - clean.cod_month == 15
    assert hit.capex_usd - clean.capex_usd == pytest.approx(1_200_000)
    assert hit.irr < clean.irr and hit.npv_usd < clean.npv_usd


def test_itc_arrives_at_month_12_or_cod_whichever_is_later():
    no_itc = BESS.model_copy(update={"itc_rate_base": 0.0})
    for schools, month in ((0, 12), (1, 26)):
        args = (BASE, 10, 80_000, thermal(), diesel(schools), PGE)
        delta = f.run_case(*args, BESS, A.finance).cashflow - f.run_case(*args, no_itc, A.finance).cashflow
        assert np.flatnonzero(np.abs(delta) > 1e-6).tolist() == [month]
        assert delta[month] == pytest.approx(8000 * 425 * 0.30 * 0.93)


def test_energy_community_raises_itc_to_40_percent():
    ec = A.finance.model_copy(update={"energy_community": True})
    assert f.run_case(BASE, 10, 80_000, thermal(), diesel(), PGE, BESS, ec).itc_usd == pytest.approx(8000 * 425 * 0.40)


def test_control_case_waits_36_months_and_pays_upgrade():
    edge = f.run_case(BASE, 10, 80_000, thermal(), diesel(), PGE, BESS, A.finance)
    ctrl = f.run_case(BASE, 10, 80_000, thermal(), diesel(), PGE, BESS, A.finance, grid_constrained_control=True)
    assert (edge.cod_month, ctrl.cod_month) == (11, 36)
    assert ctrl.capex_usd - edge.capex_usd == pytest.approx(2_750_000)
    assert edge.npv_usd > ctrl.npv_usd


def test_terminal_value_switch():
    off = A.finance.model_copy(update={"include_terminal_value": False})
    assert underwrite(fin=off).project_irr.mid < underwrite().project_irr.mid


def test_underwrite_pge_result():
    r = underwrite()
    assert r.project_irr.low < r.project_irr.mid < r.project_irr.high < 1.0
    assert r.speed_to_market_npv_delta_usd.mid > 0
    assert r.months_to_energization == R(low=10, mid=11, high=12)
    assert r.source_attribution == ["test"] and r.as_of_utc and r.generated_at_utc
    assert not any(w.startswith(("CONTRACT_TAIL", "TARIFF_NOT_CURRENT", "IRR_UNDEFINED")) for w in r.warnings)


def test_underwrite_warnings():
    assert any(w.startswith("TARIFF_NOT_CURRENT") for w in underwrite(tariff=SCE).warnings)
    assert any(w.startswith("CONTRACT_TAIL") and "48 months" in w for w in underwrite(25.0, GS5).warnings)
    broke = A.finance.model_copy(
        update={"rent_usd_per_kw_month": R(low=0, mid=0, high=0), "include_terminal_value": False}
    )
    r = underwrite(fin=broke)
    assert r.project_irr.low == f.IRR_UNDEFINED and any(w.startswith("IRR_UNDEFINED") for w in r.warnings)
