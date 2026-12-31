# TASKS.md — SDD Execution Checklist (`dataselection_v2` / `dataselection.cloud` v2.0)

## Copy-Paste Terminal Launch Prompts (For Cursor Terminal / Claude Code)

### Prompt 1 — Build All 4 Deterministic Engines (`100%` Cov) + Ashburn VA Integration Test + `PG&E GRIP` Vertical Slice
```text
Read CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md in order before writing any code.
Obey CONSTITUTION.md Sections 1–3 strictly:
- FORBID Overture Maps (ODbL 1.0 risk) — use FEMA/ORNL USA Structures (CC BY 4.0) exclusively.
- Strictly isolate Load ICA / Load Hosting Capacity >= 3.0 MW (never mix Generation/PV ICA).
- Do NOT put `source_pkgs` inside `[tool.coverage.run]` in pyproject.toml.

Complete Task 0, Task 1, Task 2, and Task 3 (P0): build the 4 deterministic 100%-covered engines, pass `tests/test_integration_ashburn_va.py` (Dominion GS-5 >= 25 MW), and execute the vertical slice for PG&E GRIP (Silicon Valley spillover / East Bay) outputting `output/pge_top5_edge_ai_warehouses.csv` and `output/ic_memo_top_site.md`. Log schemas and 3DEP height tiers in DIAGNOSTICS.md.
```

### Prompt 2 — Optional `P1` (`Landsat LST` $\Delta T_{\text{UHI}}$ + LLM Zoning PDF Hook) & Final Gate
```text
Continue following CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md.
Only after P0 deliverables exist, complete Task 4 (optional P1 Landsat 8/9 LST summer ΔT_UHI extraction and optional Zoning PDF / IC Memo prose LLM wrapper with deterministic fallbacks) and run the final 100% engine coverage gate.
```

---

## Sequential Checklist

### Task 0: Environment & YAML Configs
- [x] Create `pyproject.toml` (Python `>=3.11`, NO `source_pkgs` under `[tool.coverage.run]`).
- [x] Create `.venv` and install `pip install -e ".[dev]"`.
- [x] Create YAML files under `config/`: `utility_endpoints.yaml`, `tariffs_pge_b20.yaml`, `tariffs_sce_tou8.yaml`, `tariffs_coned_sc9.yaml`, `tariffs_dominion_gs5.yaml`, `bess_48e_tax.yaml`, and `underwriting_assumptions.yaml`.

### Task 1: Deterministic Engines (`100%` Coverage) + Ashburn VA Integration Test
- [x] Implement `src/dataselection/models.py` (`LowMidHighRange`, `WarehouseCandidate`, `ThermalPueProfile`, `DieselAirRisk`, `UnderwritingResult`).
- [x] Implement `spatial_funnel.py`, `thermal_pue.py`, `diesel_env.py`, and `finance_irr.py` (using `numpy_financial.irr()`).
- [x] Implement `tests/test_spatial_funnel.py`, `test_thermal_pue.py`, `test_diesel_env.py`, `test_finance_irr.py`, and **`tests/test_integration_ashburn_va.py`**.
- [x] **Gate 1**: `pytest --cov=dataselection.spatial_funnel --cov=dataselection.thermal_pue --cov=dataselection.diesel_env --cov=dataselection.finance_irr --cov-report=term-missing --cov-fail-under=100`

### Task 2: `P0` Data Adapters & Offline Mock Tests
- [x] Implement `utility_ica.py` (`?f=pjson` inspector, Load ICA only, `returnIdsOnly=true` + 500-ID `POST`).
- [x] Implement `fiber_peering.py` (`PeeringDB` cached REST API).
- [x] Implement `usa_structures.py` (**FEMA / ORNL `USA Structures`**; verify zero `Overture Maps` references!).
- [x] Implement `usgs_lidar_seismic.py` (3-tier height: PC `3dep-lidar-hag` COG $\to$ AWS EPT $\to$ `USA Structures HEIGHT`; `FEMA NFHL`; `USGS PGA`).
- [x] Implement `noaa_asos_landsat.py` (`ASOS/ISD` or `Open-Meteo` hourly; `P1` `Landsat` optional), `epa_air_receptors.py`, and `zoning_memo_llm.py` (template fallback).
- [x] **Gate 2**: `pytest tests/test_adapters_mock.py` passes offline.

### Task 3: Live `PG&E GRIP` Vertical Slice (`P0` Deliverable)
- [x] Run `python -m dataselection.cli inspect-ica --utility pge_grip` and record exact live field names in `DIAGNOSTICS.md`.
- [x] Run `python -m dataselection.cli run-vertical-slice --utility pge_grip` for Silicon Valley spillover / East Bay.
- [x] Verify `output/pge_top5_edge_ai_warehouses.csv`, `output/pge_top5_underwriting.yaml`, and `output/ic_memo_top_site.md` (`\$2,500`-tier IC Memo with `LowMidHighRange` `IRR/NPV`, timestamps, and full attribution).

### Task 4: Optional `P1` Enrichment & Final Acceptance Gate
- [ ] Run optional `Landsat 8/9 LST` summer $\Delta T_{\text{UHI}}$ chip extraction (fallback to YAML prior if cloudy/unavailable) and optional LLM Zoning PDF check.
- [ ] Verify zero `Overture Maps` imports anywhere in `src/` or `tests/`.
- [ ] Run final gate:
  `pytest --cov=dataselection.spatial_funnel --cov=dataselection.thermal_pue --cov=dataselection.diesel_env --cov=dataselection.finance_irr --cov-report=term-missing --cov-fail-under=100`
