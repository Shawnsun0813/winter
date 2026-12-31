import numpy as np
import pytest

from dataselection.config import Assumptions
from dataselection.models import LowMidHighRange
from dataselection.thermal_pue import build_profile, pue_hourly, wet_bulb_stull_c

A = Assumptions()
UHI = LowMidHighRange(low=1.0, mid=2.5, high=4.0)


def test_stull_published_example():
    # Stull (2011): T = 20 C, RH = 50 % -> Tw = 13.7 C
    assert wet_bulb_stull_c(np.array([20.0]), np.array([50.0]))[0] == pytest.approx(13.7, abs=0.05)


def test_curve_hits_plan_bands():
    p = lambda t, wb: float(pue_hourly(np.array([t]), np.array([wb]), A.curve)[0])  # noqa: E731
    assert p(-10, -12) == pytest.approx(1.12)
    assert p(15, 10) == pytest.approx(1.16)
    assert p(31.999, 25) == pytest.approx(1.30, abs=1e-3)
    assert p(32, 20) == pytest.approx(1.32)
    assert p(50, 25) == pytest.approx(1.45)
    assert p(25, 10) < p(25, 22)  # dry air is cheaper to cool


def test_curve_never_decreases_with_temperature():
    t = np.linspace(-10, 50, 600)
    assert (np.diff(pue_hourly(t, np.full_like(t, 18.0), A.curve)) >= -1e-12).all()


def test_profile_ranges_and_missing_hours():
    t = np.array([10.0, 20.0, 35.0, np.nan])
    rh = np.array([80.0, 60.0, 30.0, 50.0])
    prof = build_profile("TEST", t, rh, 10.0, UHI, A.curve)
    assert prof.hours_used == 3
    assert prof.billable_it_mw_avg.high < 10.0
    # Peak hour is the binding one: firm IT power is below average IT power.
    assert prof.billable_it_mw_peak.mid < prof.billable_it_mw_avg.mid
    assert prof.billable_it_mw_peak.low == pytest.approx(10.0 / prof.peak_pue.high)


@pytest.mark.parametrize("t,mw", [([np.nan], 10.0), ([20.0], 0.0)])
def test_profile_rejects_bad_input(t, mw):
    with pytest.raises(ValueError):
        build_profile("TEST", t, [50.0], mw, UHI, A.curve)
