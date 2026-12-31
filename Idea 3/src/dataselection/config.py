"""YAML loading. Every endpoint, tariff and assumption lives in config/*.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from dataselection.diesel_env import DieselSeismicRules
from dataselection.models import BessConfig, FinanceAssumptions, LowMidHighRange, Tariff
from dataselection.thermal_pue import PueCurve

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"


def load_yaml(name: str) -> dict[str, Any]:
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding="utf-8"))


def load_tariff(name: str) -> Tariff:
    return Tariff.model_validate(load_yaml(name))


def load_bess() -> BessConfig:
    return BessConfig.model_validate(load_yaml("bess_48e_tax.yaml"))


class Assumptions:
    """Typed view over underwriting_assumptions.yaml."""

    def __init__(self) -> None:
        raw = load_yaml("underwriting_assumptions.yaml")
        self.funnel: dict[str, Any] = raw["funnel"]
        self.uhi = LowMidHighRange.model_validate(raw["thermal"]["uhi_delta_c"])
        self.peak_percentile: float = raw["thermal"]["peak_percentile"]
        self.curve = PueCurve.model_validate(raw["thermal"]["curve"])
        self.rules = DieselSeismicRules.model_validate(raw["diesel_seismic"])
        self.finance = FinanceAssumptions.model_validate(raw["finance"])
        self.sources: dict[str, str] = raw["sources"]
