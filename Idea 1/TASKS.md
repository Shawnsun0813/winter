# TASKS.md — SDD Execution Checklist (`orbital_lab` v2.0)

## Copy-Paste Terminal Launch Prompts (For Cursor Terminal / Claude Code)

### Prompt 1 — Initialize & Run `P0` (`orbital_core` + `pyrosmelt` Ground-Truth Benchmarks + 40-50 Plant Atlas)
```text
Read CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md in order before writing any code.
Obey CONSTITUTION.md Section 1 (ANTI-DRIFT EXECUTION LOCK): execute strictly as a Quantitative Data Engineer; do NOT shrink the 40-50 plant atlas; do NOT add `source_pkgs` to pyproject.toml.
Complete Task 0, Task 1, and Task 2 in TASKS.md. Check off `[x]` only after each verification command passes. Run the Avilés BF-B (2025-06-01..2026-05-01) and Burns Harbor BF-C (2026-12-01..2026-12-30) benchmark tests first, log exact readings and gaps in DIAGNOSTICS.md, and generate output/a1_observability_matrix.csv and output/a1_ground_truth_curves.png.
```

### Prompt 2 — Execute `P1` (`aeroport_sar`: Orthogonal ADS-B Flow + SAR Stock) & Final Gate
```text
Continue following CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md.
Complete Task 3 and Task 4: build aeroport_sar with ADS-B departure flow (`>= 2023-11-19`, <=25MB cap) and Sentinel-1 RTC linear-power SAR stock (`>= 2017-01-01`, ENL>=600) strictly as TWO SEPARATE orthogonal series (never blended). Pass the final 100% engine coverage gate and update DIAGNOSTICS.md.
```

---

## Sequential Checklist

### Task 0: Environment & Repo Skeleton
- [x] Create `pyproject.toml` (Python `>=3.11`, NO `source_pkgs` under `[tool.coverage.run]`).
- [x] Create `.venv` and install `pip install -e ".[dev]"`.
- [x] Populate `config/engine_params.yaml`, `config/a1_global_atlas.yaml` (`40–50` GEM + USGS OFR 03-075 plants, zero mainland China plants), `config/a1_ground_truth_events.yaml`, and `config/a2_aprons.yaml`.

### Task 1: Shared Core (`orbital_core`)
- [x] Implement `src/orbital_core/env.py`, `models.py` (`LowMidHighRange`, `EquityPeriod`, `resolve_equity_share`, bitemporal base models, `DualSeriesA2Output`).
- [x] Implement `src/orbital_core/geometry.py` (UTM projection, negative erosion, `ENL`, `[100m, 400m]` annulus, `compute_forward_azimuth_deg`, `is_monitor_downwind`).
- [x] Implement `src/orbital_core/stac_window.py` (CRS-safe `<250 KB` windowed COG reads).
- [x] **Gate 1**: `pytest tests/test_geometry.py --cov=orbital_core.geometry --cov-report=term-missing --cov-fail-under=100`

### Task 2: Sub-Project A1 — `pyrosmelt` (**P0**)
- [x] Implement all 6 adapters with offline mock tests (`sentinel2_swir`, `nasa_firms`, `epa_aqs_so2` [archival `hourly_42401_{YEAR}.zip` `<2MB` Parquet cache], `airnow_live` [recent/live graceful fallback], `eea_so2` [EU UTD], `noaa_asos_wind`).
- [x] Implement `src/pyrosmelt/engine.py` (TAI, Baseline `04.00` guard, midnight-safe PIT lookup, wind-gated convective $\text{SO}_2$ operator, time-varying equity schedule).
- [x] **Gate 2a**: `pytest tests/test_pyrosmelt_engine.py tests/test_pyrosmelt_adapters_mock.py --cov=pyrosmelt.engine --cov-report=term-missing --cov-fail-under=100`
- [x] Run **Avilés BF-B (`2025-06-01..2026-05-01`)** and **Burns Harbor BF-C (`2026-12-01..2026-12-30`)** ground-truth benchmark tests; record raw pass dates and readings in `DIAGNOSTICS.md`.
- [x] Run `atlas-scan` across all `40–50` non-China plants $\to$ `output/a1_observability_matrix.csv` (zero dropped rows) + `output/a1_ground_truth_curves.png` + `output/a1_quarterly_signals.yaml`.

### Task 3: Sub-Project A2 — `aeroport_sar` (**P1**)
- [x] Implement `adsb_lol.py` (`>= 2023-11-19` hard check, `<= 25 MB` cap, offline mock test), `sentinel1_rtc.py`, and `open_meteo_era5.py`.
- [x] Implement `src/aeroport_sar/engine.py` keeping `ADS-B` flow and `Sentinel-1 SAR` linear-power same-orbit Z-score as **two separate orthogonal series**.
- [x] **Gate 3**: `pytest tests/test_aeroport_engine.py tests/test_aeroport_adapters_mock.py --cov=aeroport_sar.engine --cov-report=term-missing --cov-fail-under=100`
- [x] Execute `run-a2` and render `output/a2_dual_series_tearsheet.png`, `output/a2_adsb_flow_series.parquet`, and `output/a2_sar_stock_series.parquet`.

### Task 4: Final Acceptance & Diagnostics Sign-Off
- [x] Run full test & coverage gate:
  `pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov-report=term-missing --cov-fail-under=100`
- [x] Populate final tables in `DIAGNOSTICS.md` (plant tier counts, clear-sky coverage, `SO2` monitor matches, `ADS-B` date range, any optional key fallbacks).
