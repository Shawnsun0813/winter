import logging
from pathlib import Path

import pytest

from reit_sno.taxonomy import LLM_ENV_KEY, classify, classify_with_optional_llm, load_rules

RULES = load_rules(Path(__file__).parents[1] / "config" / "architect_taxonomy.yaml")
L1, L2, L3 = "L1_COSMETIC_SIGN", "L2_MEP_MOD", "L3_BOX_SPLIT_GREASE_HEAVY_MEP"


@pytest.mark.parametrize(
    "text,cost,tier",
    [
        ("Install channel letter sign on facade", 5_000, L1),
        ("Paint and new flooring", None, L1),
        ("Paint and new flooring", 75_000, L2),
        ("Tenant finish-out with new HVAC and lighting", 400_000, L2),
        ("Demising wall to split former anchor", 90_000, L3),
        ("Change of use from retail to clinic", 10_000, L3),
        ("Tenant fit-out. No change in use, egress or occupancy.", 250_000, L2),
        ("Install 1500 gal grease interceptor", None, L3),
        ("Address correction", None, L2),
        ("", None, L2),
    ],
)
def test_rules(text, cost, tier):
    assert classify(text, cost, RULES).tier == tier


def test_llm_is_off_without_a_key():
    def boom(_):
        raise AssertionError("must not be called")

    assert classify_with_optional_llm("new sign", None, RULES, boom, {}).tier == L1
    assert classify_with_optional_llm("new sign", None, RULES, None, {LLM_ENV_KEY: "k"}).tier == L1


def test_llm_valid_answer_is_used():
    got = classify_with_optional_llm(
        "vague work", None, RULES, lambda _: '{"ti_tier": "%s"}' % L3, {LLM_ENV_KEY: "k"}
    )
    assert (got.tier, got.reason) == (L3, "llm")


@pytest.mark.parametrize("answer", ["not json", '{"ti_tier": "L9"}'])
def test_llm_bad_answer_falls_back_and_warns(answer, caplog):
    with caplog.at_level(logging.WARNING):
        got = classify_with_optional_llm("new sign", None, RULES, lambda _: answer, {LLM_ENV_KEY: "k"})
    assert got.tier == L1
    assert caplog.records
