import logging
import math
from datetime import date
from pathlib import Path

import numpy_financial as npf
import pytest
from pydantic import ValidationError

from reit_sno import sno_engine as eng
from reit_sno.models import LowMidHighRange, PermitRecord

CFG = eng.load_finance(Path(__file__).parents[1] / "config" / "sno_finance.yaml")
L2 = "L2_MEP_MOD"
TODAY = date(2026, 12, 31)


def permit(kind="BUILDING", status="OPEN", issued=date(2026, 1, 10), pid="P1", valid=True):
    return PermitRecord(
        portal="t", permit_id=pid, project_id="J1", kind=kind, status=status, raw_type="", raw_status="",
        description="", address="", issue_date=issued, completed_date=None, cost_usd=None, lat=None, lon=None,
        is_valid=valid,
    )


def test_range_contract():
    with pytest.raises(ValidationError):
        LowMidHighRange(low=2, mid=1, high=3)
    with pytest.raises(ValidationError):
        LowMidHighRange(low=0, mid=1, high=math.inf)


def test_bands_are_ordered_and_shrink_as_work_advances():
    path = ["NOT_FILED", "PERMIT_ISSUED", "MEP_ROUGH", "MEP_FINAL", "TCO_OR_CO"]
    for tier in CFG.stage_remaining_days:
        mids = [eng.remaining_days(tier, stage, CFG).mid for stage in path]
        assert mids == sorted(mids, reverse=True) and mids[-1] == 0


def test_quarter_labels_round_trip():
    assert eng.quarter_label(date(2027, 5, 1)) == "2027Q2"
    assert eng.quarter_end("2Q27") == date(2027, 6, 30)
    assert eng.quarter_end("2026Q4") == date(2026, 12, 31)


@pytest.mark.parametrize("bad", ["5Q27", "soon"])
def test_quarter_end_rejects_bad_labels(bad):
    with pytest.raises(ValueError):
        eng.quarter_end(bad)


@pytest.mark.parametrize(
    "permits,stage",
    [
        ([], "NOT_FILED"),
        ([permit("SIGN")], "NOT_FILED"),
        ([permit(valid=False)], "NOT_FILED"),
        ([permit(status="EXPIRED_OR_CANCELLED")], "EXPIRED_OR_CANCELLED"),
        ([permit()], "PERMIT_ISSUED"),
        ([permit(), permit("MEP", "FINAL"), permit("MEP", "OPEN")], "MEP_ROUGH"),
        ([permit(), permit("MEP", "FINAL")], "MEP_FINAL"),
        ([permit(), permit("TCO_OR_CO", "FINAL", date(2026, 6, 1))], "TCO_OR_CO"),
        ([permit(), permit("TCO_OR_CO", "FINAL", date(2020, 6, 1))], "PERMIT_ISSUED"),
        ([permit("TCO_OR_CO", "FINAL")], "TCO_OR_CO"),
    ],
)
def test_derive_stage(permits, stage):
    assert eng.derive_stage(permits, TODAY, CFG).stage == stage


def test_new_trade_permits_are_not_rough_in():
    got = eng.derive_stage([permit(), permit("MEP", issued=date(2026, 12, 18))], TODAY, CFG)
    assert (got.stage, got.basis) == ("PERMIT_ISSUED", "trade permits only just issued")


def test_later_building_permit_holds_the_stage_back():
    permits = [permit("MEP", issued=date(2026, 2, 17)), permit(issued=date(2026, 11, 12))]
    got = eng.derive_stage(permits, TODAY, CFG)
    assert got.stage == "PERMIT_ISSUED" and "after every trade permit" in got.basis


def test_roll_forward_moves_old_evidence_to_today():
    got = eng.roll_forward(LowMidHighRange(low=50, mid=150, high=250), 92)
    assert (got.low, got.mid, got.high) == (0, 58, 158)


def test_stage_anchors_on_the_first_live_permit():
    got = eng.derive_stage([permit(issued=date(2026, 3, 1), pid="B"), permit(issued=date(2026, 2, 1), pid="A")], TODAY, CFG)
    assert (got.permit_id, got.permit_issued_date) == ("A", date(2026, 2, 1))


def test_same_day_permits_give_the_same_anchor_in_any_order():
    permits = [permit("MEP", pid="A"), permit(pid="C"), permit(pid="B")]
    assert {eng.derive_stage(order, TODAY, CFG).permit_id for order in (permits, permits[::-1])} == {"B"}


@pytest.mark.parametrize("spent,stage", [(90, "MEP_ROUGH"), (50, "PERMIT_ISSUED"), (5, "NOT_FILED")])
def test_stage_from_spend(spent, stage):
    got = eng.stage_from_spend(spent, 100, CFG)
    assert got.stage == stage and got.basis.startswith("DISCLOSED_SPEND_PROXY")


def test_stage_from_spend_rejects_zero_cost():
    with pytest.raises(ValueError):
        eng.stage_from_spend(1, 0, CFG)


def test_weather_delay_adds_days_except_after_tco():
    base, late = eng.remaining_days(L2, "MEP_ROUGH", CFG), eng.remaining_days(L2, "MEP_ROUGH", CFG, 10)
    assert late.mid - base.mid == 10
    assert eng.remaining_days(L2, "MEP_ROUGH", CFG, -5) == base
    assert eng.remaining_days(L2, "TCO_OR_CO", CFG, 10).high == 0


def test_cash_dates_and_slippage():
    dates = eng.cash_rent_dates(date(2027, 1, 1), LowMidHighRange(low=0, mid=10, high=100), 90)
    assert dates[0] == date(2027, 4, 1)
    slip = eng.slippage_days(dates, "1Q27")
    assert (slip.low, slip.mid, slip.high) == (1, 11, 101)


def test_cash_flow_vector_shape():
    flows = eng.ti_cash_flows(1000, 120, 5, 61, 120)
    assert len(flows) == 121 and flows[0] == -1000
    assert flows[1:4] == [-5, -5, -5] and flows[4] == 10


def test_irr_matches_numpy_financial_and_orders_by_speed():
    flows = eng.ti_cash_flows(1000, 240, 0, 0, 120)
    assert eng.annual_irr(flows) == pytest.approx((1 + npf.irr(flows)) ** 12 - 1)
    got = eng.landlord_ti_irr(1000, 240, 5, LowMidHighRange(low=30, mid=200, high=500), CFG)
    assert got.low < got.mid < got.high


def test_irr_without_any_rent_is_total_loss(caplog):
    with caplog.at_level(logging.WARNING):
        assert eng.annual_irr([-100, -1, -1]) == -1.0
    assert caplog.records


def test_irr_non_convergence_is_flagged(monkeypatch, caplog):
    monkeypatch.setattr(eng.npf, "irr", lambda _: float("nan"))
    with caplog.at_level(logging.WARNING):
        assert eng.annual_irr([-100, 10]) == -1.0
    assert caplog.records


def test_irr_rejects_zero_capex():
    with pytest.raises(ValueError):
        eng.landlord_ti_irr(0, 1, 0, LowMidHighRange(low=0, mid=0, high=0), CFG)
