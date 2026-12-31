# PLAN.md — Technical Architecture & Data Contracts (`dataselection_v2` / `dataselection.cloud` v2.0)

## 1. Repository Layout

```text
dataselection_v2/
├── CONSTITUTION.md
├── CLAUDE.md
├── SPEC.md
├── PLAN.md
├── TASKS.md
├── DIAGNOSTICS.md
├── .cursor/rules/sdd-lock.mdc
├── pyproject.toml
├── config/
│   ├── utility_endpoints.yaml         # PG&E GRIP, SCE DRPEP, ConEd Load ICA REST configs
│   ├── tariffs_pge_b20.yaml           # PG&E B-20 (3-15 MW demand $/kW-mo + TOU $/kWh)
│   ├── tariffs_sce_tou8.yaml          # SCE TOU-8 industrial tariff
│   ├── tariffs_coned_sc9.yaml         # ConEd SC-9 industrial tariff
│   ├── tariffs_dominion_gs5.yaml      # Dominion VA GS-5 (>= 25 MW minimum-demand ratchet)
│   ├── bess_48e_tax.yaml              # Standalone BESS Sec. 48E ITC (0.30 base / 0.40 energy-comm)
│   └── underwriting_assumptions.yaml  # CapEx, rent $/kW-mo, seismic/diesel penalties, ΔT_UHI priors
├── src/
│   ├── dataselection/
│   │   ├── __init__.py
│   │   ├── models.py                  # Pydantic v2 schemas (LowMidHighRange, provenance, outputs)
│   │   ├── spatial_funnel.py          # 100% cov: IXP <=35km, area, feeder 300m, nDSM, flood, wind cone
│   │   ├── thermal_pue.py             # 100% cov: Psychrometric wet-bulb hourly PUE(t) & P_IT,billable
│   │   ├── diesel_env.py              # 100% cov: BAAQMD/SCAQMD 305m downwind penalty + high-PGA CapEx
│   │   ├── finance_irr.py             # 100% cov: Monthly DCF, BESS 48E ITC, npf.irr() [LOW/MID/HIGH]
│   │   ├── adapters/
│   │   │   ├── utility_ica.py         # ArcGIS FeatureServer Load ICA (returnIdsOnly + 500-ID POST)
│   │   │   ├── fiber_peering.py       # PeeringDB REST (/api/fac, /api/netfac, local cache)
│   │   │   ├── usa_structures.py      # FEMA/ORNL USA Structures (CC BY 4.0; ZERO Overture Maps!)
│   │   │   ├── usgs_lidar_seismic.py  # 3DEP nDSM tiered COG->EPT->HEIGHT + FEMA NFHL + USGS PGA
│   │   │   ├── noaa_asos_landsat.py   # NOAA ASOS/ISD (Open-Meteo fallback) + Landsat 8/9 LST ΔT_UHI
│   │   │   ├── epa_air_receptors.py   # EPA AQS/AirData PM2.5/NO2 + NCES schools / HIFLD hospitals
│   │   │   └── zoning_memo_llm.py     # Optional LLM (Zoning PDF + IC Memo prose; template fallback)
│   │   └── cli.py                     # `inspect-ica`, `run-vertical-slice`, `render-memo`
├── tests/
│   ├── test_spatial_funnel.py
│   ├── test_thermal_pue.py
│   ├── test_diesel_env.py
│   ├── test_finance_irr.py
│   ├── test_adapters_mock.py
│   └── test_integration_ashburn_va.py # Mandatory Ashburn VA (Dominion GS-5 >= 25 MW) E2E test
├── data_cache/
└── output/
    ├── pge_top5_edge_ai_warehouses.csv
    ├── pge_top5_underwriting.yaml
    └── ic_memo_top_site.md
```

## 2. `pyproject.toml` Specification (NO `source_pkgs`!)
- Python `>=3.11`; `src/` layout exposing `dataselection`.
- Runtime deps: `pydantic>=2.6`, `pyyaml>=6.0`, `numpy>=1.26`, `numpy-financial>=1.0.0`, `scipy>=1.12`, `pandas>=2.2`, `pyarrow>=15.0`, `shapely>=2.0`, `pyproj>=3.6`, `httpx>=0.27`, `rasterio>=1.3.9`, `pystac-client>=0.7.5`, `planetary-computer>=1.0.0`.
- Dev deps: `pytest>=8.0`, `pytest-asyncio>=0.23`, `pytest-cov>=5.0`.
- **Mandatory `[tool.coverage.run]`**:
  ```toml
  [tool.pytest.ini_options]
  pythonpath = ["src"]
  asyncio_mode = "auto"

  [tool.coverage.run]
  branch = false
  ```
  (Do NOT define `source_pkgs`.)

## 3. Core Pydantic v2 Contracts (`src/dataselection/models.py`)
- `LowMidHighRange(low: float, mid: float, high: float)`: Finite floats, `low <= mid <= high`.
- `HeightSourceTier = Literal["PC_3DEP_HAG_COG", "AWS_3DEP_EPT", "USA_STRUCTURES_HEIGHT_FALLBACK"]`.
- `WarehouseCandidate`: `structure_id`, `lat`, `lon`, `footprint_sqft`, `nearest_ixp_id`, `ixp_distance_km`, `feeder_id`, `load_hc_mw`, `feeder_distance_m`, `ndsm_p95_m`, `roof_flatness_std_m`, `height_source_tier`, `fema_flood_zone`, `seismic_pga_g`, `downwind_school_count_305m`, `downwind_hospital_count_305m`, `source_attribution`, `generated_at_utc`.
- `ThermalPueProfile`: `station_id`, `uhi_delta_c: LowMidHighRange`, `annual_avg_pue: LowMidHighRange`, `peak_pue: LowMidHighRange`, `billable_it_mw_avg: LowMidHighRange`, `billable_it_mw_peak: LowMidHighRange`.
- `DieselAirRisk`: `rule_jurisdiction`, `triggered_305m_buffer: bool`, `background_pm25_ug_m3: float | None`, `added_delay_months: LowMidHighRange`, `tier4_dpf_scr_capex_usd: LowMidHighRange`, `seismic_capex_usd: LowMidHighRange`.
- `UnderwritingResult`: `site_id`, `tariff_id`, `power_mw`, `billable_it_mw: LowMidHighRange`, `total_capex_usd: LowMidHighRange`, `bess_itc_usd: LowMidHighRange`, `speed_to_market_npv_delta_usd: LowMidHighRange`, `project_irr: LowMidHighRange`, `project_npv_usd: LowMidHighRange`, `as_of_utc`, `generated_at_utc`, `source_attribution`, `warnings: list[str]`.

## 4. Technical Pitfall Cures & Deterministic Engine Equations

### 4.1 `utility_ica.py` (ArcGIS `Load ICA` Isolation)
- Inspect `{feature_server_url}/{layer_id}?f=pjson` first to verify exact `Load` capacity field name (e.g., `Load_HC_MW`, `Available_Load_MW`, or `ICA_Load_kW / 1000.0`). **Reject any layer flagged `Generation` / `PV`.**
- Query spatial envelope using **`returnIdsOnly=true`**, then chunk OBJECTIDs in batches of **`500`** via HTTP `POST` (`outSR=4326`, `f=geojson`) to avoid Esri `maxRecordCount` truncation and URL-length errors.

### 4.2 `usa_structures.py` (License-Clean Footprints)
- Query **FEMA / ORNL `USA Structures`** public ArcGIS FeatureServer (`CC BY 4.0` / federal open data) strictly inside the spatial envelopes of `Load ICA >= 3.0 MW` feeders intersecting `PeeringDB <= 35 km`.
- Compute projected UTM polygon area in sq ft (`m² * 10.76391`); filter `40,000 <= footprint_sqft <= 120,000` (with configurable override for `>= 25 MW` campus integration test).
- **Zero `Overture Maps` code or imports permitted.**

### 4.3 `usgs_lidar_seismic.py` (`nDSM` Cloud-Native Tiered Cure)
Do **NOT** attempt to read a nonexistent nationwide seamless `1m DSM` COG. Only after Layers 1–2 + `USA Structures` narrow candidates to `~50–250` buildings, execute this deterministic 3-tier height lookup per polygon:
1. **Primary (`PC_3DEP_HAG_COG`)**: Microsoft Planetary Computer STAC `3dep-lidar-hag` (or `3dep-lidar-dsm` minus `3dep-seamless` `1m` bare-earth `DEM`) via `/vsicurl/` HTTP Range window read (`<250 KB` per building). Compute `ndsm_p95_m` (`>= 9.5 m` = `31 ft`) and `roof_flatness_std_m` on eroded roof pixels.
2. **Secondary (`AWS_3DEP_EPT`)**: Windowed bounding-box read against `s3://usgs-lidar-public/{project}/ept.json` (when `pdal` is installed / public project overlaps).
3. **Tertiary (`USA_STRUCTURES_HEIGHT_FALLBACK`)**: Use the `HEIGHT` attribute bundled in `USA Structures` (converted ft $\to$ m where unit is ft), widening `height_uncertainty` and logging tier count in `DIAGNOSTICS.md`.
- Always query `FEMA NFHL` (`Zone AE / A / VE` hard-exclude) and `USGS` Seismic Hazard `PGA` (high-`PGA >= 0.40 g` adds `\$15–\$25 / sq ft` slab/seismic isolation CapEx).

### 4.4 `thermal_pue.py` (`100%` Coverage)
- Hourly wet-bulb approximation (Stull 2011 deterministic formula from dry-bulb $T_{\text{db}}$ °C and relative humidity `RH %`).
- Effective outdoor air temperature: $T_{\text{eff}}(t) = T_{\text{db}}(t) + \Delta T_{\text{UHI}}$ (default YAML prior `[1.0, 2.5, 4.0] °C` if `Landsat LST` clear summer scene is unavailable in `P0`).
- Piecewise deterministic cooling `PUE` curve (free-cooling economizer $\le 15^\circ\text{C} \to$ `PUE = 1.12–1.16`; evaporative/hybrid transition $\to$ `1.16–1.30`; mechanical chiller peak $\ge 32^\circ\text{C} \to$ `1.32–1.45`).
- Billable IT load:
  $$P_{\text{IT, billable}}(t) = \frac{P_{\text{Feeder\_ICA}}}{\text{PUE}(T_{\text{eff}}(t),\, T_{\text{wb}}(t))}$$

### 4.5 `diesel_env.py` (`100%` Coverage)
- Compute wind-weighted downwind exposure cone (`±35°` around prevailing `ASOS` plume bearings, plus full `305 m` radius check for school proximity under **`BAAQMD Reg 2 Rule 5`** & **`SCAQMD Rule 1401 / 1401.1`**).
- If any K-12 school (`NCES`) or hospital (`HIFLD`) lies within `305 m (1,000 ft)` — OR `background_pm25 >= 12.0 µg/m³` within `500 m`:
  - `triggered_305m_buffer = True`
  - `added_delay_months = LowMidHighRange(12.0, 15.0, 18.0)`
  - `tier4_dpf_scr_capex_usd = LowMidHighRange(950_000.0, 1_200_000.0, 1_500_000.0)`
- Seismic CapEx adder (`PGA >= 0.40 g`): `footprint_sqft * LowMidHighRange(15.0, 20.0, 25.0)` USD.

### 4.6 `finance_irr.py` (`100%` Coverage — `numpy_financial.irr()`)
- Monthly DCF (`120` operating months after construction + interconnection delay):
  - **Base Scenario (Grid-Constrained Control)**: `36-month` substation delay + utility upgrade CapEx share (`\$1.5M–\$4.0M`).
  - **Edge AI Conversion Scenario (With `Load ICA >= 3.0 MW`)**: `10–12 month` build-out (`+ added_delay_months` if `diesel_env` triggered), `\$0` upstream substation upgrade fee, annual tariff charges computed deterministically from YAML (`PG&E B-20`, `SCE TOU-8`, `ConEd SC-9`, or **`Dominion GS-5`** `>= 25 MW` minimum-demand ratchet contract term), plus **Standalone `BESS` (`2 MW / 8 MWh` scalable)** receiving **`Sec. 48E` ITC (`0.30` base / `0.40` energy community)** applied in Month 12 tax credit monetization to shave peak demand charges (`\$/kW-mo`).
  - Output `project_irr = LowMidHighRange(low, mid, high)` via `numpy_financial.irr()` (annualized `(1 + r_mo)**12 - 1`), `project_npv_usd`, and `speed_to_market_npv_delta_usd`.

### 4.7 Mandatory Ashburn VA Integration Test (`tests/test_integration_ashburn_va.py`)
- Uses a **generic commercial/industrial coordinate in Ashburn, Loudoun County, VA** (`39.0437, -77.4875`, **NOT** claiming a named third-party operator's building) with `25.0 MW` campus load, `IAD` Dulles hourly weather parameters, Ashburn `IXP` distance `< 5 km`, and `config/tariffs_dominion_gs5.yaml` (`>= 25 MW` minimum-demand ratchet).
- Runs `spatial_funnel -> thermal_pue -> diesel_env -> finance_irr` end-to-end and asserts `LowMidHighRange` validity, `USD` amounts, decimal rates, timestamps, and `source_attribution`.
