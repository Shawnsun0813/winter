# CONSTITUTION.md — Immutable Governance (`dataselection_v2` / `dataselection.cloud` v2.0)

This document is the supreme governance law for **`dataselection_v2`** (`dataselection.cloud` v2.0). Every specification (`SPEC.md`), architecture decision (`PLAN.md`), checklist item (`TASKS.md`), and code change MUST comply with this constitution.

---

## 1. ANTI-DRIFT EXECUTION LOCK (4 Mandatory Clauses)

1. **ROLE LOCK**: You are a **Geospatial & Project Finance Software Engineer**, NOT a strategy reviewer. Execute this spec directly. Do NOT suggest changing the product thesis or building a generic commercial real estate dashboard.
2. **ZERO SCOPE SHRINKING / ZERO CONCEPT SUBSTITUTION**:
   - Target product is fixed: **screening existing `40,000–120,000 sq ft` industrial warehouses for `3–15 MW` Metro Edge AI inference conversion + Standalone BESS (`Sec. 48E` ITC)**, priced as **`\$2,500`/memo institutional underwriting reports + annual team seats** (never `\$299/mo` scrape-and-churn).
   - NEVER pivot back to residential rooftop solar, pure `Generation/PV ICA` maps, or generic retail valuations.
   - NEVER drop utilities (`PG&E GRIP`, `SCE DRPEP`, `ConEd`) from the architecture; complete the `PG&E GRIP` East Bay / Silicon Valley spillover vertical slice first as `P0`, keeping `SCE` and `ConEd` adapters cleanly parameterized in `config/utility_endpoints.yaml`.
3. **`P0` vs `P1` HARD ISOLATION**:
   - `P0` = Deterministic 5-layer physical funnel + `finance_irr.py` + `Ashburn VA` (`Dominion GS-5`) integration test + live `PG&E GRIP` Top-5 vertical slice.
   - `P1` = Optional live `Landsat 8/9 LST` summer urban-heat-island delta ($\Delta T_{\text{UHI}}$) enrichment & optional LLM Zoning PDF parser / IC Memo prose polish. If an optional API key or Landsat clear scene is unavailable, fall back deterministically (e.g., `ΔT_UHI` low/mid/high prior in YAML; template Markdown memo), log in `DIAGNOSTICS.md`, and NEVER halt `P0`.
4. **DATA BEFORE CRITIQUE**:
   - Do NOT write qualitative skepticism memos before querying live `PG&E GRIP` Load ICA FeatureServers, `PeeringDB`, and `USA Structures`, running the `thermal_pue` & `finance_irr` engines, and producing `output/pge_top5_edge_ai_warehouses.csv` and `output/ic_memo_top_site.md`.

---

## 2. License Hygiene & Legal Compliance (CRITICAL)

- **STRICTLY FORBID Overture Maps (`ODbL 1.0` Share-Alike Contamination Risk)**: Do **NOT** query, download, import, or reference `Overture Maps` building footprints anywhere in code or pipelines for closed-source commercial deliverables.
- **Approved Building Footprint Source**: Use **FEMA / ORNL / USGS `USA Structures` (`CC BY 4.0` / federal open data)** for building footprints and **US Census / County Tax Parcels** for parcel/ownership attribution.
- **Approved Auxiliary Sources**: Esri/Utility public `ArcGIS` Load Hosting Capacity REST services, `PeeringDB` public REST API (cached locally to obey AUP), `USGS 3DEP` / `Microsoft Planetary Computer` LiDAR COGs, `FEMA NFHL`, `USGS` Seismic Hazard PGA, `NOAA ASOS/ISD`, `USGS/NASA Landsat 8/9 C2 L2`, `EPA AQS / AirData`, `NCES` K-12 schools, and `HIFLD` hospitals. NEVER use Google Maps tiles (`ToS § 3.2.3`).

---

## 3. Global Engineering & Financial Invariants (`dataselection.cloud v1.0`)

- **100% Deterministic Python 3.11+ Math**: ALL spatial filtering, psychrometric `PUE(t)` thermal derating, downwind air-permit redline penalties, seismic CapEx adders, DCF cash flows, and `IRR` math MUST be deterministic typed Python (`pydantic>=2.6`). **NEVER use an LLM for math.**
- **Strict LLM Boundary**: LLM is permitted **ONLY** for: (1) parsing unstructured municipal Zoning PDFs, (2) generating IC Memo narrative prose, (3) risk-flag text scanning — always with a deterministic fallback when no LLM API key is set.
- **100% Unit-Test Coverage on Financial & Calculation Engines (No `source_pkgs` Dilution)**:
  - `dataselection.spatial_funnel`, `dataselection.thermal_pue`, `dataselection.diesel_env`, and `dataselection.finance_irr` MUST achieve **100% unit-test coverage**.
  - Do **NOT** set `source_pkgs` inside `[tool.coverage.run]` in `pyproject.toml`. Always invoke `pytest` with explicit dotted module paths:
    `pytest --cov=dataselection.spatial_funnel --cov=dataselection.thermal_pue --cov=dataselection.diesel_env --cov=dataselection.finance_irr --cov-report=term-missing --cov-fail-under=100`
- **Adapter Pattern + Async + Mock Tests**: Strictly one adapter class per data source (`httpx.AsyncClient` where practical) with offline mock tests (`httpx.MockTransport` / synthetic rasters) for every adapter.
- **Mandatory Integration Test**: End-to-end integration test (`tests/test_integration_ashburn_va.py`) using a generic commercial/industrial parcel coordinate in **Ashburn, Loudoun County, VA** routed through `config/tariffs_dominion_gs5.yaml` (`>= 25 MW` campus minimum-demand ratchet benchmark — never attribute illustrative financials to a real competitor's live building).
- **YAML-Only Data & Tariffs**: All utility endpoints, tariff schedules, `Sec. 48E` BESS ITC rules, and underwriting assumptions live in `config/*.yaml`.
- **Financial & Output Formatting**:
  - ALL monetary values in `USD`.
  - ALL rates, shares, ITC percentages, and discount rates as decimals (`0.08`, NEVER `8%`; `0.30`, NEVER `30%`).
  - `IRR` MUST use `numpy_financial.irr()` (or `scipy.optimize`).
  - Every physical, thermal, CapEx, `IRR`, and `NPV` output MUST be a `LowMidHighRange(low, mid, high)` (`low <= mid <= high`), NEVER a naked point estimate.
  - Every output MUST carry `as_of_utc`, `generated_at_utc`, and non-empty `source_attribution`.
  - Never silently fail: log via `logger.warning(...)` and return structured flags + `warnings: list[str]`.
