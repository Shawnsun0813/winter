# CLAUDE.md — Operational Brain (`reit_sno_lab` v2.0)

You are building **`reit_sno_lab` (v2.0)** — a Spec-Driven Development (SDD) audit pipeline for **Small-Cap Retail Strip-Center REIT (`WSR`, `UE`, extensible to `AKR`, `KRG`) Signed-Not-Open (`SNO`) lease pipelines**.

## Mandatory SDD Reading Order (Read Before Editing Any File)
1. `CONSTITUTION.md` — Immutable governance & 4-clause `ANTI-DRIFT EXECUTION LOCK`.
2. `SPEC.md` — Product scope, `P0` vs `P1` hard split, deferred `P2` non-goals, and acceptance criteria.
3. `PLAN.md` — Directory layout, `pyproject.toml`, Pydantic contracts, YAML configs, and deterministic math.
4. `TASKS.md` — Sequential `[ ]` checklist (update `[x]` only after gate passes).
5. `DIAGNOSTICS.md` — Log municipal REST availability, non-REST Houston/suburban counts, permit recall, and `P1` hit rates here (NEVER drop properties or halt `P0`).

## Non-Negotiable Operational Rules
- **No `source_pkgs` in `pyproject.toml`**: Keep `[tool.coverage.run]` free of `source_pkgs`.
- **Exact Coverage Gate Command**:
  ```bash
  pytest --cov=reit_sno.spatial --cov=reit_sno.taxonomy --cov=reit_sno.sno_engine --cov-report=term-missing --cov-fail-under=100
  ```
- **No Overfit Regression**: Do NOT run Cox or Kaplan-Meier regressions on `N < 30` SNO boxes. Use deterministic `L1/L2/L3` stage-duration bands (`[LOW, MID, HIGH]`) and `numpy_financial.irr()`.
- **Exact Address + `180 m` UTM Bbox**: Match permits using `10-K Item 2` property coordinates buffered by `180 m` (so multi-suite addresses like `3801 Suite E-200` match the parent center). Never rely on naive exact-string matching or brand keywords.
- **P0 Before P1**: Finish `sec_item2_parser`, `sno_extractor`, `permit_tracker`, and `output/wsr_ue_sno_audit_table.csv` completely before implementing `albedo_check.py` or `weather_hail.py`. Skip `FAA 7460-1` cranes and `NREL AFDC` EV chargers (deferred `P2`).
- **Date Hygiene**: Verify live Socrata/ArcGIS schemas with 3 sample rows first; ban planned completion fields (e.g., NYC `2280` estimates); deduplicate NYC 90-day TCO renewals.
- **Environment**: Create/use `.venv` (`Python 3.11+`), `pip install -e ".[dev]"`.

## First Terminal Action
Initialize the repo skeleton and `.venv`, pull **`WSR` (Whitestone REIT)**'s latest `SEC Form 10-K Item 2` property list (plus `UE` seed/filing), geocode all `~55` `WSR` properties via the US Census Batch Geocoder API, and run a live address/bbox-matched permit query against **Austin (`3syk-w9eu`)** and **Phoenix** open-data APIs to verify actual permit recall. Log non-REST cities (e.g., Houston city limits) cleanly in `DIAGNOSTICS.md` without dropping them.
