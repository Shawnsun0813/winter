# CLAUDE.md — Operational Brain (`orbital_lab` v2.0)

You are building **`orbital_lab` (v2.0)** — a Spec-Driven Development (SDD) Space + Ground Multi-Sensor Physical Fundamentals Engine for heavy industry (`pyrosmelt`, **P0**) and aerospace/auto delivery hubs (`aeroport_sar`, **P1**).

## Mandatory SDD Reading Order (Read Before Editing Any File)
1. `CONSTITUTION.md` — Immutable governance & 4-clause `ANTI-DRIFT EXECUTION LOCK`.
2. `SPEC.md` — Scope, `P0` vs `P1` split, non-goals, and *Given / When / Then* acceptance criteria.
3. `PLAN.md` — Directory layout, `pyproject.toml`, Pydantic contracts, YAML schemas, and deterministic equations.
4. `TASKS.md` — Sequential `[ ]` checklist (execute strictly in order, marking `[x]` as verified).
5. `DIAGNOSTICS.md` — Log every schema quirk, cloud gap, missing station, or unobservable site here (NEVER delete sites or halt `P0`).

## Non-Negotiable Operational Rules
- **No `source_pkgs` in `pyproject.toml`**: Keep `[tool.coverage.run]` free of `source_pkgs` so CLI/plot files do not dilute the 100% engine coverage gate.
- **Exact Coverage Gate Command**:
  ```bash
  pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov-report=term-missing --cov-fail-under=100
  ```
- **Isolate P0 and P1**: Build and verify `orbital_core` + `pyrosmelt` (A1) completely before touching `aeroport_sar` (A2). Never mix A1 and A2 signals. Never mathematically blend clean `ADS-B` flow counts with noisy `Sentinel-1 SAR` backscatter.
- **Historical vs. Live $\text{SO}_2$**: Use zero-auth EPA AQS `hourly_42401_{YEAR}.zip` (stream/filter to target FIPS `<2 MB` Parquet) + EEA UTD for historical backtests; use `EPA AirNow API` only for recent/live windows (graceful fallback when `AIRNOW_API_KEY` is unset).
- **Archive Bounds**: `adsblol/globe_history` daily archives start **`2023-11-19`** (do NOT fetch pre-`2023-11-19` dates and NEVER download multi-GB full-globe tarballs — enforce `<= 25 MB` payload cap). `Sentinel-1 RTC` starts **`2017-01-01`** (capturing pre-2019-03 737 MAX baseline).
- **Remote-Sensing Guardrails**: Reproject WGS84 to `src.crs` before windowing (`<250 KB` `/vsicurl/` Range reads only); handle Sentinel-2 Baseline `04.00` `-0.1` offset without double-subtracting; mask clouds on the `[100m, 400m]` annular ring (never inside `hot_core`); enforce Americas UTC midnight-safe PIT lookup (`staleness_days <= 1`).
- **Environment**: Create/use `.venv` (`Python 3.11+`), install editable (`pip install -e ".[dev]"`). Run all math deterministically in Python; never use LLM for math.

## First Terminal Action
Initialize the repo skeleton and `.venv`, implement `orbital_core` + `pyrosmelt` adapters (`sentinel2_swir`, `nasa_firms`, `epa_aqs_so2`, `airnow_live`, `eea_so2`, `noaa_asos_wind`) and `pyrosmelt/engine.py`, pass 100% engine coverage, and immediately run the **Avilés BF-B (`2025-06-01..2026-05-01`)** and **Burns Harbor BF-C (`2026-12-01..2026-12-30`)** ground-truth benchmark tests. Output actual overpass dates, clear-sky counts, wind-gated $\text{SO}_2$ readings, and log gaps in `DIAGNOSTICS.md`.
