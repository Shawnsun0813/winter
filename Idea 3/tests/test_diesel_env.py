import pytest

from dataselection.config import Assumptions
from dataselection.diesel_env import ZERO, assess_diesel_risk, seismic_capex_usd

R = Assumptions().rules


def assess(schools=0, hospitals=0, pm=8.0, pm_dist=100.0, pga=0.7):
    return assess_diesel_risk("BAAQMD Reg 2 Rule 5", schools, hospitals, pm, pm_dist, 80_000, pga, R)


def test_clean_site_has_no_penalty():
    d = assess()
    assert not d.triggered_305m_buffer and d.added_delay_months == ZERO and d.tier4_dpf_scr_capex_usd == ZERO


@pytest.mark.parametrize("kw", [{"schools": 1}, {"hospitals": 1}, {"pm": 12.0, "pm_dist": 500.0}])
def test_each_trigger_applies_delay_and_capex(kw):
    d = assess(**kw)
    assert d.triggered_305m_buffer and len(d.trigger_reasons) == 1
    assert (d.added_delay_months.low, d.added_delay_months.high) == (12.0, 18.0)
    assert d.tier4_dpf_scr_capex_usd.mid == 1_200_000


@pytest.mark.parametrize("pm,dist", [(None, 100.0), (15.0, None), (11.9, 100.0), (15.0, 501.0)])
def test_pm25_needs_both_high_reading_and_close_monitor(pm, dist):
    assert not assess(pm=pm, pm_dist=dist).triggered_305m_buffer


def test_seismic_adder():
    s = seismic_capex_usd(100_000, 0.40, R)
    assert (s.low, s.mid, s.high) == (1_500_000, 2_000_000, 2_500_000)
    assert seismic_capex_usd(100_000, 0.39, R) == ZERO
