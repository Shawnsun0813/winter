# CLAUDE.md — Operational Brain (`dataselection_v2` / `dataselection.cloud` v2.0)

You are building **`dataselection_v2`** — a Spec-Driven Development (SDD) **`3–15 MW` Edge AI Warehouse Conversion & Standalone `BESS` (`Sec. 48E` ITC) Underwriting Engine**.

## Mandatory SDD Reading Order (Read Before Editing Any File)
1. `CONSTITUTION.md` — Immutable governance, license lock, & 4-clause `ANTI-DRIFT EXECUTION LOCK`.
2. `SPEC.md` — 5-layer funnel, `P0` vs `P1` split, license hygiene, and *Given / When / Then* criteria.
3. `PLAN.md` — Directory layout, `pyproject.toml`, Pydantic contracts, YAML tariffs, 3DEP `nDSM` fallback chain, and exact math.
4. `TASKS.md` — Sequential `[ ]` checklist (update `[x]` only after gate passes).
5. `DIAGNOSTICS.md` — Log FeatureServer schemas, LiDAR tier fallbacks, receptor flags, and funnel drop counts here (NEVER halt `P0`).

## Non-Negotiable Operational Rules
- **FORBID Overture Maps**: Never query or reference `Overture Maps` (`ODbL 1.0` risk). Use **FEMA / ORNL / USGS `USA Structures` (`CC BY 4.0`)** exclusively for building footprints.
- **`Load ICA` ONLY**: Strictly isolate **Load Hosting Capacity (`Load_HC_MW >= 3.0 MW`)** — never mix `Generation/PV ICA`. Inspect live `?f=pjson` metadata first and fetch using `returnIdsOnly=true` + 500-ID chunked `POST` requests.
- **No `source_pkgs` in `pyproject.toml`**: Keep `[tool.coverage.run]` free of `source_pkgs`.
- **Exact Coverage Gate Command**:
  ```bash
  pytest --cov=dataselection.spatial_funnel --cov=dataselection.thermal_pue --cov=dataselection.diesel_env --cov=dataselection.finance_irr --cov-report=term-missing --cov-fail-under=100
  ```
- **3DEP `nDSM` Cloud Tiering**: Do NOT try reading a nonexistent nationwide seamless `1m DSM`. Filter down to `~50–250` candidate warehouses first, then query: (1) Primary: Planetary Computer `3dep-lidar-hag` / `3dep-lidar-dsm` minus `3dep-seamless` COG HTTP Range; (2) Secondary: `s3://usgs-lidar-public/{project}/ept.json`; (3) Tertiary: `USA Structures` `HEIGHT` attribute (log tier in `DIAGNOSTICS.md`).
- **Tariff Routing**: Use `PG&E B-20`, `SCE TOU-8`, `ConEd SC-9` for `3–15 MW` Edge AI warehouses; route `Dominion GS-5` strictly to `>= 25 MW` campus integration test (`tests/test_integration_ashburn_va.py`).
- **Deterministic Math & Decimal Rates**: `pydantic` v2 + `numpy_financial.irr()` + `LowMidHighRange` + USD + decimals (`0.08`, never `8%`). LLM strictly for Zoning PDF parsing, risk scanning, and IC Memo prose.

## First Terminal Action
Initialize the repo skeleton and `.venv`, build the 4 deterministic engines + `tests/test_integration_ashburn_va.py`, pass 100% engine coverage, and immediately execute the **single-utility vertical slice (`PG&E GRIP` in Silicon Valley spillover / East Bay)**: pull `Load ICA >= 3.0 MW` feeders, intersect `PeeringDB <= 35 km` + `USA Structures 40k–120k sq ft` + `3DEP nDSM >= 9.5 m`, run `thermal_pue` + `diesel_env` + `finance_irr` on the Top 5 warehouses, and generate `output/pge_top5_edge_ai_warehouses.csv` and `output/ic_memo_top_site.md`.
