"""Rule-based L1/L2/L3 fit-out classifier, with an optional LLM hook that is off by default."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import get_args

import yaml
from pydantic import BaseModel

from reit_sno.models import TiTier

logger = logging.getLogger(__name__)

LLM_ENV_KEY = "REIT_SNO_LLM_API_KEY"


class TaxonomyRules(BaseModel):
    l3_patterns: list[str]
    l3_negations: list[str]
    l2_patterns: list[str]
    l1_patterns: list[str]
    l1_max_cost_usd: float
    default_tier: TiTier


class TierResult(BaseModel):
    tier: TiTier
    reason: str


def load_rules(path: Path) -> TaxonomyRules:
    return TaxonomyRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _first_match(patterns: list[str], text: str) -> str | None:
    for pattern in patterns:
        found = re.search(pattern, text, re.IGNORECASE)
        if found:
            return found.group(0).lower()
    return None


def classify(work_description: str, reported_cost_usd: float | None, rules: TaxonomyRules) -> TierResult:
    """Heaviest matching tier wins. A cosmetic job at or above the cost cap is promoted to L2."""
    text = work_description or ""
    for negation in rules.l3_negations:
        text = re.sub(negation, " ", text, flags=re.IGNORECASE)

    if hit := _first_match(rules.l3_patterns, text):
        return TierResult(tier="L3_BOX_SPLIT_GREASE_HEAVY_MEP", reason=f"rule:L3 '{hit}'")
    if hit := _first_match(rules.l2_patterns, text):
        return TierResult(tier="L2_MEP_MOD", reason=f"rule:L2 '{hit}'")
    if hit := _first_match(rules.l1_patterns, text):
        if reported_cost_usd is not None and reported_cost_usd >= rules.l1_max_cost_usd:
            return TierResult(tier="L2_MEP_MOD", reason=f"rule:L1 '{hit}' but cost at or above cap")
        return TierResult(tier="L1_COSMETIC_SIGN", reason=f"rule:L1 '{hit}'")
    return TierResult(tier=rules.default_tier, reason="rule:default (no keyword matched)")


def classify_with_optional_llm(
    work_description: str,
    reported_cost_usd: float | None,
    rules: TaxonomyRules,
    llm: Callable[[str], str] | None,
    env: Mapping[str, str],
) -> TierResult:
    """Use the LLM only when a key is set. Any invalid answer falls back to the rules."""
    fallback = classify(work_description, reported_cost_usd, rules)
    if llm is None or not env.get(LLM_ENV_KEY):
        return fallback
    try:
        tier = json.loads(llm(work_description))["ti_tier"]
    except Exception as exc:  # the hook is third-party code; the rules always have an answer
        logger.warning("LLM tier hook failed, using rules: %r", exc)
        return fallback
    if tier not in get_args(TiTier):
        logger.warning("LLM returned unknown tier %r, using rules", tier)
        return fallback
    return TierResult(tier=tier, reason="llm")
