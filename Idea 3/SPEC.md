# SPEC.md — Product & Functional Specification (`dataselection_v2` / `dataselection.cloud` v2.0)

## 1. Problem Statement ("The What & Why")
Metro **AI Inference** requires low network latency near urban Internet Exchange Points (`IXPs`), yet new utility transmission substations face `36–48 month` interconnection queues. Infrastructure developers need a deterministic geospatial + project-finance funnel that identifies **existing `40,000–120,000 sq ft` industrial warehouses** capable of converting to **`3–15 MW` Edge AI inference facilities** (paired with **Standalone `BESS` under `Sec. 48E` `30%–40%` ITC**) in `9–12 months` instead of `36+ months`.

**Product & Pricing Model**: Built for institutional **`\$2,500`/memo single-site/corridor underwriting reports and annual team seats** (avoiding `\$299/mo` export-and-churn exposure).

## 2. The 5-Layer Physical Funnel & Finance Engine
1. **Layer 1 — Medium-Voltage Load Capacity (`utility_ica.py`)**: Public ArcGIS FeatureServers for **`Load ICA / Load Hosting Capacity` ONLY** (`PG&E GRIP`, `SCE DRPEP`, `ConEd`). Hard filter: **`Load_HC_MW >= 3.0 MW`** (strictly isolate Load ICA; never mix `Generation/PV ICA`).
2. **Layer 2 — Fiber Latency (`fiber_peering.py`)**: `PeeringDB` zero-key REST API (`/api/fac`, `/api/netfac`). Hard filter: `<= 35.0 km` to core `IXP` / carrier hotel.
3. **Layer 3 — 3D Geometry, Flood & Seismic (`lidar_seismic.py`)**: **FEMA / ORNL / USGS `USA Structures` (`CC BY 4.0`)** footprints (`40,000–120,000 sq ft`, **NO Overture Maps!**) + `USGS 3DEP` building height `nDSM >= 9.5 m` (`30–32 ft` clear height for slab-on-grade overhead busways & liquid-cooling `CDU` piping) & roof-flatness variance; hard-exclude `FEMA NFHL` 100-year flood zones; overlay `USGS` Seismic `PGA` (`+\$15–\$25/sq ft` structural/slab isolation CapEx in high-`PGA` zones).
4. **Layer 4 — Microclimate `PUE` & Billable IT Power (`thermal_pue.py`)**: 10-year hourly dry-bulb / wet-bulb from nearest `NOAA ASOS/ISD` (or cached `Open-Meteo` hourly) + `Landsat 8/9 C2 L2` (`100 m`) summer urban-heat-island delta ($\Delta T_{\text{UHI}}$) $\to$ deterministic billable IT load:
   $$P_{\text{IT, billable}}(t) = \frac{P_{\text{Feeder\_ICA}}}{\text{PUE}\bigl(T_{\text{db}}(t) + \Delta T_{\text{UHI}},\, T_{\text{wb}}(t)\bigr)}$$
5. **Layer 5 — Backup Diesel Air-Permit Redline (`diesel_env.py`)**: `NOAA ASOS` wind rose + `EPA AQS / AirData` background `PM2.5 / NO2` + public `NCES` K-12 schools / `HIFLD` hospitals. Under **`BAAQMD Reg 2 Rule 5`** & **`SCAQMD Rule 1401 / 1401.1`**, flag downwind `305 m (1,000 ft)` sensitive receptor exposures $\to$ inject **`+12–18 months` schedule delay** and **`+\$1,200,000` `Tier-4 Final DPF/SCR` CapEx** into the DCF.
6. **Deterministic Finance Engine (`finance_irr.py`)**: YAML tariff tables (`PG&E B-20`, `SCE TOU-8`, `ConEd SC-9`, plus `Dominion GS-5 >= 25 MW` ratchet for the Ashburn VA integration test), 24-month speed-to-market arbitrage, and **Standalone `BESS` (`Sec. 48E` `30%–40%` ITC)** peak shaving (unaffected by the 2027 solar ITC cliff). Output **`LowMidHighRange` `IRR` & `NPV` (USD)** via `numpy_financial.irr()`.

## 3. Scope Split: `P0` vs `P1`
| Tier | Component | Deliverable | Blocking Rule |
| :--- | :--- | :--- | :--- |
| **`P0` (Build First)** | All 4 deterministic 100%-cov engines + `PG&E GRIP` East Bay / Silicon Valley vertical slice + `Ashburn VA` (`Dominion GS-5`) integration test | `output/pge_top5_edge_ai_warehouses.csv`, `output/ic_memo_top_site.md`, passing `test_integration_ashburn_va.py` | Mandatory core. `SCE` & `ConEd` endpoints configured in YAML for seamless expansion. |
| **`P1` (Optional Enrichment)** | Live `Landsat 8/9 LST` $\Delta T_{\text{UHI}}$ chip extraction + optional LLM Zoning PDF risk parser & IC Memo prose polish | Replaces YAML `ΔT_UHI` prior & template prose when keys/clear scenes exist | Isolated; fall back cleanly to YAML priors & deterministic Markdown template if unavailable. |

## 4. Explicit Non-Goals (Forbidden Changes)
- Do **NOT** use `Overture Maps` (`ODbL 1.0` share-alike contamination risk).
- Do **NOT** mix `Generation/PV ICA` with `Load ICA`.
- Do **NOT** pivot back to residential rooftop solar or perpetual solar roof-lease valuations (post-July 4, 2026 solar Safe-Harbor cliff does NOT affect standalone `BESS` `Sec. 48E`).
- Do **NOT** apply `Dominion GS-5` (`>= 25 MW`) to `< 15 MW` warehouses; keep it strictly for `>= 25 MW` campus underwriting / the Ashburn VA integration test.
- Do **NOT** claim the tool replaces an official utility `System Impact Study (SIS)` — label clearly as a pre-application screening funnel narrowing 10,000+ buildings to the Top 25 candidates.
- Do **NOT** use an LLM for any math calculation.

## 5. Verifiable Acceptance Criteria (*Given / When / Then*)
1. **License Cleanliness**:
   - *Given* the repository source tree,
   - *When* checked for building-footprint dependencies,
   - *Then* zero imports or downloads reference `Overture Maps`, and all footprints originate from `FEMA / ORNL / USGS USA Structures` (`CC BY 4.0`).
2. **Load ICA Isolation & Chunked Querying**:
   - *Given* `PG&E GRIP` ArcGIS FeatureServer,
   - *When* `utility_ica.py` executes,
   - *Then* it inspects `?f=pjson`, isolates Load Hosting Capacity `>= 3.0 MW`, fetches via `returnIdsOnly=true` + `500`-ID chunked `POST`s, and logs exact schema fields in `DIAGNOSTICS.md`.
3. **PG&E Vertical Slice Delivered**:
   - *Given* Silicon Valley spillover / East Bay bounding box,
   - *When* `python -m dataselection.cli run-vertical-slice --utility pge_grip` runs,
   - *Then* `output/pge_top5_edge_ai_warehouses.csv` (Top 5 warehouses `40k–120k sq ft`, `<= 35 km` IXP, `nDSM >= 9.5 m`, flood-free) and `output/ic_memo_top_site.md` (`\$2,500`-tier institutional IC Memo with `[LOW, MID, HIGH]` `IRR`/`NPV`, PUE derating, receptor flags, timestamps, and attribution) are written.
4. **Ashburn VA Integration Test Passes**:
   - *Given* a generic commercial/industrial coordinate in Ashburn, Loudoun County, VA (`>= 25 MW` campus scenario),
   - *When* `pytest tests/test_integration_ashburn_va.py` runs,
   - *Then* the pipeline executes end-to-end using `config/tariffs_dominion_gs5.yaml` and passes all Pydantic range, USD, decimal-rate, and attribution invariants.
5. **100% Deterministic Engine Coverage**:
   - *Given* offline unit & mock tests,
   - *When* `pytest --cov=dataselection.spatial_funnel --cov=dataselection.thermal_pue --cov=dataselection.diesel_env --cov=dataselection.finance_irr --cov-report=term-missing --cov-fail-under=100` runs,
   - *Then* coverage equals `100%`.
