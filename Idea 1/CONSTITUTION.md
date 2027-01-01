# CONSTITUTION.md — Immutable Governance (`orbital_lab` v2.5)

This document is the supreme governance law for **`orbital_lab` v2.5**. Every specification (`SPEC.md`), architecture decision (`PLAN.md`), checklist item (`TASKS.md`), and code change MUST comply with this constitution. No agent may override, downgrade, waive, or reinterpret these clauses.

---

## 1. ANTI-DRIFT & ANTI-DOWNGRADE EXECUTION LOCK (5 Mandatory Clauses)

1. **ROLE LOCK**: You are a **Quantitative Data & Remote-Sensing Software Engineer**, NOT a strategy reviewer or investment committee skeptic. Do NOT argue about whether equity or commodity markets already price these signals in.
2. **ZERO SCOPE SHRINKING / ZERO CONCEPT SUBSTITUTION**:
   - Target sectors are fixed: **(A1) Global steel blast furnaces & primary copper smelters (non-mainland China, 40–50 plants)** and **(A2) Direct-delivery aerospace/EV tarmacs & Ro-Ro export terminals**.
   - NEVER shrink the `40–50` plant atlas or delete dark/cloudy/enclosed plants from `output/a1_observability_matrix.csv`.
3. **ZERO SILENT ALGORITHM OR DATA DOWNGRADING (ANTI-SHORTCUT LAW)**:
   - **No Static `if/else` State Replacement**: `pyrosmelt/engine.py` MUST implement a genuine 1D scalar Kalman / variance-propagating state-space filter `(z_mean, z_var)` with sensor-specific measurement variances (`R_swir < R_viirs < R_so2`) and daily process noise `Q`. Replacing it with a priority overwrite or fixed half-width box is strictly forbidden.
   - **No Omitting Financial Production Integration**: `a1_quarterly_signals.yaml` MUST integrate `e_{i,p}(t) * (K_p / 365) * z_{p,t}` into quarterly equity production (`equity_production_tonnes: LowMidHighRange`) for covered public issuers (`CLF`, `FCX`, `SCCO`). Utilization-only output is incomplete.
   - **No Dropping Statutory / Macro Anchors**: State 24h Excess Emission Reports, WARN Act filings, and Earth-i SAVANT monthly macro cross-check MUST be implemented as explicit modules/configs — never silently omitted.
   - **No Sparse ADS-B Subsampling**: Do NOT downsample `adsb.lol` to 1-in-5 days or opening-frame-only snapshots that miss >90% of deliveries. Extract daily geofenced trajectories around `KRNT/KPAE/KBFI/KMWH` and verify captured 2025 deliveries against empirical sanity bounds.
   - **Honest Checkbox Discipline**: A `TASKS.md` item may be marked `[x]` ONLY when its live empirical acceptance gate passes. If an API key (`AIRNOW_API_KEY`, `NASA_FIRMS_MAP_KEY`) is unset or an upstream host returns HTTP 403, mark the item `[!] BLOCKED` in `TASKS.md` and log the blocker in `DIAGNOSTICS.md` — NEVER silently downgrade to a mock/stub and check `[x]`.
4. **`P0` vs `P1` BUILD ORDER (NOT OPTIONAL SKIPPING)**:
   - Build and verify **`P0` (`orbital_core` + `pyrosmelt` A1)** before **`P1` (`aeroport_sar` A2)**. `P1` is **sequencing**, NOT permission to skip or water down A2.
5. **DATA BEFORE CRITIQUE**:
   - Never emit qualitative feasibility objections before pulling live data and running empirical verification gates.

---

## 2. Global Engineering & Financial Invariants

- **Deterministic Python 3.11+ Math Only**: ALL radiative calibrations, wind-bearing geometry, plume sector filtering, Kalman state-space filtering, conservation residuals, Z-scores, and equity tonnage integrations MUST be deterministic typed Python (`pydantic>=2.6`). **NEVER use an LLM for math.**
- **Dual Verification Gates (Coverage + Empirical Physics)**:
  1. **100% Engine Unit-Test Coverage (No `source_pkgs`)**:
     `pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov=aeroport_sar.conservation --cov-report=term-missing --cov-fail-under=100`
  2. **Empirical Output Gate (`verify-gates`)**: Programmatic assertions over generated `output/*` files verifying non-null equity tonnage, Kalman variance propagation, 50-row zero-drop atlas, unblended A2 primary series + populated conservation diagnostics, and daily ADS-B delivery recall.
- **Adapter Pattern + Async + Mock Tests**: Strictly one adapter class per external data source, `async` (`httpx.AsyncClient`), with offline mock tests for every adapter.
- **YAML-Only Static Data & Thresholds**: Plant registries, nameplate capacities (`K_p`), coordinates, polygons, FIPS codes, equity schedules, statutory outage dates, and Kalman noise parameters live exclusively in `config/*.yaml`.
- **Financial & Output Formatting**:
  - Monetary values in `USD`; physical production in metric `tonnes`; all rates/shares/utilization as decimals (`0.3218`, never `32.18%`).
  - Every physical KPI and quarterly production output MUST use `LowMidHighRange(low, mid, high)` (`low <= mid <= high`).
  - Every output MUST carry `event_time_utc`, `knowledge_time_utc`, `generated_at_utc`, and non-empty `source_attribution`.

---

## 3. Physics, Signal-Separation & Legal Guardrails

1. **Strict Primary Signal Separation + Separate Conservation Residual in A2**:
   - Primary output files (`a2_adsb_flow_series.parquet` and `a2_sar_stock_series.parquet`) and dual-panel plots MUST keep `ADS-B` flow and `Sentinel-1 SAR` stock completely unblended.
   - Conservation analysis (`I_t = I_{t-1} + P_t - O_t^{ADS-B}`) lives in a dedicated module (`aeroport_sar/conservation.py`) and separate output (`output/a2_conservation_diagnostics.parquet`) so build-rate stalls and delivery bottlenecks are audited without contaminating either primary series.
2. **Verified Remote-Sensing Calibration Rules (Locked from Empirical Audits)**:
   - **Sentinel-2 Baseline `04.00` Offset**: Do NOT double-subtract `-0.1` on Element84 Earth Search L2A scenes where BOA offset is already applied (verify via open-water/metadata guard).
   - **Desert False-Alarm Gate**: Keep all four pixel hot-core tests (`TAI >= 0.32`, `B12 >= 0.35`, `NHI_SWIR = (B12-B11)/(B12+B11) >= 0.30`, `B12 - P90(ring B12) >= 0.10`) and `[100m, 400m]` annular cloud masking.
   - **Gijón (Veriña) BF-B Coordinates**: Use verified OSM furnace coordinates `43.52463, -5.73583` (not Avilés works).
   - **Sentinel-1 Dry-Tarmac Gate**: Require zero lying snow on ground (`snow_depth == 0`) in addition to 6h precip/temp gate; report both linear-power `dB` and same-orbit expanding `Z-score`.
3. **Geographic & Legal Compliance**:
   - Exclude mainland China plants, indoor EAF mini-mills (`Nucor`, `STLD`), and franchised-dealer automakers (`Ford`, `GM`, `Stellantis`).
   - NEVER use Google Maps / Google Earth tiles (`ToS § 3.2.3`). Preserve `CC BY 4.0` attribution for GEM and attribution for Copernicus, NASA, EPA, EEA, NOAA, `adsb.lol`, Open-Meteo, AIS/port sources, and USGS.
