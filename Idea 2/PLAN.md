# PLAN.md — Technical Architecture & Data Contracts (`reit_sno_lab` v2.0)

## 1. Repository Layout

```text
reit_sno_lab/
├── CONSTITUTION.md
├── CLAUDE.md
├── SPEC.md
├── PLAN.md
├── TASKS.md
├── DIAGNOSTICS.md
├── .cursor/rules/sdd-lock.mdc
├── pyproject.toml
├── config/
│   ├── reit_universe.yaml             # WSR (0001175535), UE (0001611547), extensible AKR, KRG
│   ├── municipal_portals.yaml         # Verified live Socrata/ArcGIS endpoint & field maps
│   ├── architect_taxonomy.yaml        # Deterministic L1/L2/L3 regex & cost-tier rules
│   └── sno_finance.yaml               # Stage duration [LOW, MID, HIGH] days, TI $/sqft, free-rent days
├── src/
│   ├── reit_sno/
│   │   ├── __init__.py
│   │   ├── models.py                  # Pydantic v2 contracts
│   │   ├── spatial.py                 # 100% cov: UTM 180m parcel bbox & point-in-radius matching
│   │   ├── taxonomy.py                # 100% cov: Deterministic L1/L2/L3 classifier + optional LLM hook
│   │   ├── sno_engine.py              # 100% cov: Deterministic SNO stage -> Cash Rent & npf.irr() TI IRR
│   │   ├── adapters/
│   │   │   ├── sec_item2_parser.py    # P0: SEC EDGAR 10-K Item 2 + US Census Batch Geocoder
│   │   │   ├── sno_extractor.py       # P0: 10-Q Supplemental PDF parser (regex + optional LLM JSON)
│   │   │   ├── permit_tracker.py      # P0: Async Socrata/ArcGIS REST fetcher (no login/CAPTCHA)
│   │   │   ├── albedo_check.py        # P1: Sentinel-2 L2A 10m white-TPO roof step-change
│   │   │   └── weather_hail.py        # P1: NOAA ASOS/Open-Meteo rain/freeze + SPC/MRMS >=1.75" hail
│   │   ├── plots.py                   # 300-DPI audit table visual & Cash Rent waterfall PNG
│   │   └── cli.py                     # `phase0-discover`, `run-p0`, `run-p1`, `render`
├── tests/
│   ├── test_spatial.py
│   ├── test_taxonomy.py
│   ├── test_sno_engine.py
│   └── test_adapters_mock.py
├── data/
│   └── reit_properties.parquet
├── data_cache/
└── output/
    ├── wsr_ue_sno_audit_table.csv
    ├── wsr_ue_sno_summary.yaml
    └── sno_cash_rent_waterfall.png
```

## 2. `pyproject.toml` Specification (NO `source_pkgs`!)
- Python `>=3.11`; `src/` layout exposing `reit_sno`.
- Runtime deps: `pydantic>=2.6`, `pyyaml>=6.0`, `numpy>=1.26`, `numpy-financial>=1.0.0`, `pandas>=2.2`, `pyarrow>=15.0`, `shapely>=2.0`, `pyproj>=3.6`, `httpx>=0.27`, `beautifulsoup4>=4.12`, `lxml>=5.1`, `pypdf>=4.0`, `pystac-client>=0.7.5`, `rasterio>=1.3.9`, `matplotlib>=3.8`.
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

## 3. Core Pydantic v2 Contracts (`src/reit_sno/models.py`)
1. `LowMidHighRange(low: float, mid: float, high: float)` (`low <= mid <= high`, finite floats).
2. `PermitApiStatus = Literal["OPEN_REST_SOCRATA", "OPEN_REST_ARCGIS", "NO_PUBLIC_REST_PORTAL"]`.
3. `TiTier = Literal["L1_COSMETIC_SIGN", "L2_MEP_MOD", "L3_BOX_SPLIT_GREASE_HEAVY_MEP"]`.
4. `PermitStage = Literal["NOT_FILED", "PERMIT_ISSUED", "MEP_ROUGH", "MEP_FINAL", "TCO_OR_CO", "EXPIRED_OR_CANCELLED"]`.
5. `PropertyRecord`: `ticker`, `property_id`, `property_name`, `street_address`, `city`, `state`, `postal_code`, `gla_sqft`, `lat`, `lon`, `county`, `apn_or_bbl: str | None`, `permit_api_status`, `source_attribution`, `generated_at_utc`.
6. `SnoBoxAuditRow`: `ticker`, `property_id`, `anchor_box_label`, `vacated_tenant`, `box_sqft`, `annual_cash_base_rent_usd`, `ti_tier`, `current_stage`, `permit_id`, `permit_issued_date`, `days_elapsed`, `expected_remaining_days: LowMidHighRange`, `expected_cash_rent_quarter: str`, `cash_rent_slippage_days: LowMidHighRange`, `landlord_ti_irr: LowMidHighRange`, `gaap_straight_line_note`, `p1_roof_albedo_step_date: date | None`, `p1_hail_hit_flag: bool | None`, `as_of_utc`, `generated_at_utc`, `source_attribution`, `warnings: list[str]`.

## 4. `P0` Component Design

### 4.1 `sec_item2_parser.py` & US Census Batch Geocoder
- Query `https://data.sec.gov/submissions/CIK{cik}.json` using compliant header `User-Agent: ReitSnoResearch/2.0 (contact@dataselection.cloud)`.
- Locate the latest `10-K`, parse `Item 2 (Properties)` HTML tables into standardized addresses/GLA (`WSR ~55`, `UE ~75`).
- Batch-geocode via zero-key `https://geocoding.geo.census.gov/geocoder/locations/addressbatch` (`Public_AR_Current`), logging unmatched rows in `DIAGNOSTICS.md` (with single-address retry + YAML seed override table for edge formatting cases).
- Save `data/reit_properties.parquet` keeping **100% of `10-K` properties**.

### 4.2 `sno_extractor.py`
- Parse latest `10-Q` Supplemental PDF (or local `data_cache/` copy) for vacated anchor boxes (`Big Lots`, `Party City`, `Joann`, `Rite Aid`, `Conn's`) and disclosed `SNO` annualized cash base rent pipeline (`USD`) + management target commencement quarters.
- Regex/table parser is the mandatory deterministic default; optional LLM structured-JSON extraction runs only when an LLM API key is configured.

### 4.3 `permit_tracker.py` & `spatial.py` (`100%` Coverage)
- **Live Schema Check First (`phase0-discover`)**: Fetch 3 sample rows (`$limit=3` or `resultRecordCount=3`) from each public portal and write exact column mappings into `config/municipal_portals.yaml`:
  - **Austin** (Socrata `3syk-w9eu`), **NYC** (Socrata `rbx6-tga4` permits + `pkdm-hqz6` CO/TCO), **Dallas / San Antonio / Phoenix** (discover verified open ArcGIS FeatureServer or Socrata IDs).
  - **Houston / non-REST suburbs**: Explicitly tag `NO_PUBLIC_REST_PORTAL` in `data/reit_properties.parquet` and log counts in `DIAGNOSTICS.md`.
- **Spatial Matching (`spatial.py`)**:
  - `build_parcel_search_bbox(lon, lat, radius_m=180.0) -> tuple[float, float, float, float]` (UTM-meter buffer converted back to WGS84) captures multi-suite retail addresses inside one strip center.
  - `is_point_within_radius_m(lon1, lat1, lon2, lat2, radius_m=180.0) -> bool`.
- **Date Hygiene**: Ban planned/estimated completion fields (e.g., NYC electrical `completion_date` with year `2280`); deduplicate NYC `"Renewal Without Change"` 90-day TCOs (keep earliest post-permit `TCO / CO` date); quarantine `completed_date < issue_date` (`is_valid=False`, warning logged).

### 4.4 `taxonomy.py` (`100%` Coverage)
- Deterministic Architect keyword/cost classifier over `work_description` + `reported_cost_usd` (rules in `config/architect_taxonomy.yaml`):
  - `L1_COSMETIC_SIGN`: Signage, awning, paint, minor finish (`< USD 75,000`, no MEP/structural work).
  - `L2_MEP_MOD`: Standard inline HVAC/electrical/plumbing tenant fit-out.
  - `L3_BOX_SPLIT_GREASE_HEAVY_MEP`: Demising walls / box split, change of occupancy, commercial kitchen grease interceptor / hood exhaust, medical/fitness trenching, or electrical service / switchgear / transformer upgrade.
- Optional LLM JSON classifier hook strictly gated behind env key, validating output against `TiTier`.

### 4.5 `sno_engine.py` (`100%` Coverage — ZERO Small-Sample Overfitting)
- **NO Cox / Kaplan-Meier regression on `N < 30` boxes.**
- Compute remaining days to `TCO / CO` deterministically from `config/sno_finance.yaml` stage-remaining lookup table `[low_days, mid_days, high_days]` indexed by `(ti_tier, current_stage)`, plus optional weather-delay add-on (`p1_delay_days`, default `0.0` when `P1` is absent).
- Map `expected_cash_rent_date = as_of_date + expected_remaining_days + contractual_free_rent_days` $\to$ fiscal quarter (`"2027Q2"`).
- Separate **Cash Base Rent** (`cash_rent_usd`) from **GAAP Straight-Line Rent** (flagged explicitly in `gaap_straight_line_note`).
- Compute **Landlord `TI` Payback `IRR` (`numpy_financial.irr()`)**: 120-month cash flow vector with upfront `-ti_capex_usd`, monthly vacant-box `CAM`/tax leakage during build-out months (`-vacant_carry_usd_per_mo`), and `+annual_cash_base_rent_usd / 12` starting at `expected_cash_rent_date`, outputting `LowMidHighRange(low, mid, high)` across `[high_days, mid_days, low_days]`.

## 5. `P1` Optional Physical Enrichment (Strictly Isolated After `P0`)
- **`albedo_check.py`**: For anchor boxes `>= 25,000 sq ft` (`>= 2,322 m²`, `23+` native `10 m` pixels), reads `Sentinel-2 L2A` `B02/B03/B04/B08/SCL` (inward `10 m` erosion) and computes Liang (2001) broadband albedo $\alpha_t = 0.356\,\rho_{\text{B02}} + 0.130\,\rho_{\text{B04}} + 0.373\,\rho_{\text{B08}} + 0.141\,\rho_{\text{B03}}$. Flags step-changes from `<= 0.25` to `>= 0.55` sustained `>= 3` clear passes (`temp_min > 3°C`).
- **`weather_hail.py`**: Queries `Open-Meteo` / `NOAA ASOS` heavy-rain (`>= 15 mm/day`) & freeze (`temp_max < 0°C`) outdoor trenching disruption days + `NOAA SPC` annual hail CSV (`mag >= 1.75"`, `<= 3.0 km`) / optional `MRMS MESH`.
- **Omitted**: `FAA 7460-1` cranes (`>200 ft` threshold) and `NREL AFDC` EV chargers are NOT built in v2.0.
