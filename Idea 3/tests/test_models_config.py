import pytest
from pydantic import ValidationError

from dataselection.config import CONFIG_DIR, Assumptions, load_bess, load_tariff
from dataselection.models import LowMidHighRange, Tariff


@pytest.mark.parametrize("v", [(2, 1, 3), (1, 3, 2), (float("nan"), 1, 2), (1, 2, float("inf"))])
def test_range_rejects_disorder_and_non_finite(v):
    with pytest.raises(ValidationError):
        LowMidHighRange(low=v[0], mid=v[1], high=v[2])


def test_range_helpers():
    assert LowMidHighRange.from_values([3, 1, 2]) == LowMidHighRange(low=1, mid=2, high=3)
    assert LowMidHighRange(low=1, mid=2, high=3).scaled(-1) == LowMidHighRange(low=-3, mid=-2, high=-1)


def test_every_config_loads_with_decimal_rates():
    files = sorted(p.name for p in CONFIG_DIR.glob("tariffs_*.yaml"))
    assert files == ["tariffs_coned_sc9.yaml", "tariffs_dominion_gs5.yaml", "tariffs_pge_b20.yaml", "tariffs_sce_tou8.yaml"]
    for name in files:
        assert load_tariff(name).source
    assert (load_bess().itc_rate_base, load_bess().itc_rate_energy_community) == (0.30, 0.40)
    assert Assumptions().finance.discount_rate.high < 1


def test_tariff_validation():
    raw = load_tariff("tariffs_pge_b20.yaml").model_dump()
    gap = {**raw, "seasons": raw["seasons"][:2]}
    with pytest.raises(ValidationError, match="calendar month"):
        Tariff.model_validate(gap)
    raw["seasons"][0]["energy_charges"][0]["hour_share"] = 0.9
    with pytest.raises(ValidationError, match="sum to 1.0"):
        Tariff.model_validate(raw)
