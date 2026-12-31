# CONSTITUTION.md — Immutable Governance (`orbital_lab` v2.0)

This document is the supreme governance law for **`orbital_lab`**. Every specification (`SPEC.md`), architecture decision (`PLAN.md`), checklist item (`TASKS.md`), and code change MUST comply with this constitution. No agent may override, waive, or reinterpret these clauses.

---

## 1. ANTI-DRIFT EXECUTION LOCK (4 Mandatory Clauses)

1. **ROLE LOCK**: You are a **Quantitative Data & Remote-Sensing Software Engineer**, NOT a strategy reviewer or investment committee skeptic. Do NOT argue about whether equity or commodity markets already price these signals in. Execute the specification and measure empirical outputs.
2. **ZERO SCOPE SHRINKING / ZERO CONCEPT SUBSTITUTION**:
   - Target sectors are fixed: **(A1) Global steel blast furnaces & primary copper smelters (non-mainland China)** and **(A2) Direct-delivery aerospace/EV tarmacs & Ro-Ro export terminals**.
   - NEVER shrink the `40–50` plant atlas to a single-company or 1-plant demo.
   - NEVER delete enclosed, cloudy, or unobservable smelters from the denominator. Keep every plant in `output/a1_observability_matrix.csv` stratified into explicit tiers (`TIER_1_SWIR_CLEAR`, `TIER_2_SO2_AUGMENTED`, `TIER_3_DARK_ENCLOSED_BLINDSPOT`).
   - NEVER replace `A1` or `A2` with an unrelated industry or asset class.
3. **`P0` vs `P1` HARD ISOLATION**:
   - Build and complete **`P0` (`pyrosmelt`: Sub-Project A1)** end-to-end FIRST before starting **`P1` (`aeroport_sar`: Sub-Project A2)**.
   - Within `A1` and `A2`, optional adapters (e.g., `EPA AirNow API` or `NASA FIRMS` when env keys are unset) and `P1` sensor gaps MUST degrade gracefully and be recorded in `DIAGNOSTICS.md`. They MUST NEVER halt, block, or invalidate `P0`.
   - Sub-project `A1` and Sub-project `A2` share ONLY `orbital_core` plumbing (geometry, STAC windowed reader, bitemporal Pydantic contracts). NEVER blend smelter heat/gas and tarmac SAR/ADS-B into a composite score.
4. **DATA BEFORE CRITIQUE**:
   - NEVER emit qualitative criticism, feasibility objections, or "don't build this" memos before pulling real public data and producing real CSV/Parquet tables and diagnostic charts.

---

## 2. Global Engineering & Financial Invariants

- **Deterministic Python 3.11+ Math Only**: ALL radiative calibrations, wind-bearing geometry, plume sector filtering, state-space filtering, Z-scores, and equity-weighted aggregations MUST be deterministic typed Python (`pydantic>=2.6`). **NEVER use an LLM for math or numerical estimation.**
- **Strict LLM Boundary**: LLM usage (not required for core `orbital_lab` execution) is permitted ONLY for: (1) parsing unstructured outage/incident text, (2) generating memo narratives, (3) risk-flag text scanning — always backed by a deterministic fallback when no LLM API key is set.
- **100% Engine Unit-Test Coverage (No `source_pkgs` Dilution)**:
  - Deterministic calculation modules (`orbital_core.geometry`, `pyrosmelt.engine`, `aeroport_sar.engine`) MUST achieve **100% test coverage**.
  - Do **NOT** set `source_pkgs` inside `[tool.coverage.run]` in `pyproject.toml`. Invoke `pytest` with explicit dotted module names:
    `pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov-report=term-missing --cov-fail-under=100`
- **Adapter Pattern + Async + Mock Tests**: Strictly ONE adapter class per external data source, `async` (`httpx.AsyncClient`) where practical, and offline mock unit tests (`httpx.MockTransport` + in-memory GeoTIFFs / synthetic CSVs) for every adapter.
- **YAML-Only Static Data & Thresholds**: Store all plant registries, coordinates, WKT polygons, monitor FIPS codes, equity schedules, ground-truth windows, and physical thresholds under `config/*.yaml`. Never hardcode target lists or numerical thresholds in `.py` files.
- **Financial & Output Formatting**:
  - Monetary values strictly in `USD`.
  - All rates, utilization scores, cloud ratios, and equity shares strictly as decimals (`0.3218`, NEVER `32.18%`).
  - Any IRR helper MUST use `numpy_financial.irr()` or `scipy.optimize`.
  - Every physical metric and quarterly KPI output MUST use `LowMidHighRange(low, mid, high)` (`low <= mid <= high`), never naked point estimates.
  - Every output MUST carry `event_time_utc`, `knowledge_time_utc`, `generated_at_utc`, and non-empty `source_attribution`.
  - Never silently fail: catch network, CRS, missing-asset, and `NoData` errors explicitly, log via `logger.warning(...)`, and return `is_valid=False` with `warnings: list[str]`.

---

## 3. Physics, Signal-Separation & Legal Guardrails

1. **Strict Signal Separation in A2**: NEVER blend clean terrestrial `ADS-B` flight counts with noisy `Sentinel-1 SAR` radar backscatter into a single score or equation. Publish and plot them as **two separate orthogonal series**.
2. **Historical vs. Real-Time $\text{SO}_2$ Separation**: EPA AQS (`hourly_42401_{YEAR}.zip`) is a multi-month-lagged historical archive; real-time/recent 30-day US readings require `EPA AirNow API` (`AIRNOW_API_KEY`). EU uses `EEA Up-To-Date` air quality feeds.
3. **Geographic & Legal Compliance**:
   - Exclude mainland China plants from the global atlas.
   - Exclude franchised-dealer automakers (`Ford`, `GM`, `Stellantis`) and indoor EAF steel mini-mills (`Nucor`, `Steel Dynamics`).
   - NEVER scrape or use Google Maps / Google Earth tiles (`ToS § 3.2.3`). Use only `USDA NAIP` (public domain) and `Sentinel-2 L2A` for alignment diagnostics, and retain `CC BY 4.0` attribution for `Global Energy Monitor` plus attribution for Copernicus, NASA, EPA, EEA, NOAA, `adsb.lol`, Open-Meteo, and USGS.
