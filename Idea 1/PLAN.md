# PLAN.md — Technical Architecture & Data Contracts (`orbital_lab` v2.0)

## 1. Repository Layout

```text
orbital_lab/
├── CONSTITUTION.md
├── CLAUDE.md
├── SPEC.md
├── PLAN.md
├── TASKS.md
├── DIAGNOSTICS.md
├── .cursor/rules/sdd-lock.mdc
├── pyproject.toml
├── config/
│   ├── engine_params.yaml
│   ├── a1_global_atlas.yaml           # 40-50 GEM steel BF + USGS OFR 03-075 Cu smelters (non-China)
│   ├── a1_ground_truth_events.yaml    # Avilés BF-B, Burns Harbor BF-C, Cleveland C-6, Dearborn, Miami, Huelva, Gresik
│   └── a2_aprons.yaml                 # KMWH, KRNT, KPAE, KBFI, TSLA Austin, PORT_ZEEBRUGGE
├── src/
│   ├── orbital_core/
│   │   ├── __init__.py
│   │   ├── env.py                     # GDAL HTTP Range env setup (/vsicurl/)
│   │   ├── models.py                  # Pydantic v2 base contracts
│   │   ├── geometry.py                # 100% cov: UTM buffer, ENL, annular ring, spherical plume azimuth
│   │   └── stac_window.py             # CRS-safe rasterio windowed COG reader (<250 KB/pass)
│   ├── pyrosmelt/                     # P0 — Sub-Project A1
│   │   ├── __init__.py
│   │   ├── adapters/
│   │   │   ├── sentinel2_swir.py      # Element84 Earth Search v1 (sentinel-2-l2a B12/B11/B8A/SCL)
│   │   │   ├── nasa_firms.py          # NASA FIRMS VIIRS 375m nighttime FRP (keyless graceful fallback)
│   │   │   ├── epa_aqs_so2.py         # Historical zero-auth EPA AirData hourly_42401_{YEAR}.zip
│   │   │   ├── airnow_live.py         # Live/recent EPA AirNow API (AIRNOW_API_KEY graceful fallback)
│   │   │   ├── eea_so2.py             # EU EEA Up-To-Date hourly SO2 (Huelva, Avilés/Gijón)
│   │   │   └── noaa_asos_wind.py      # Nearest-airport NOAA ASOS/ISD hourly wind (Open-Meteo fallback)
│   │   ├── engine.py                  # 100% cov: TAI, wind-gated SO2 state-space, equity schedule
│   │   └── plots.py                   # 300-DPI observability matrix & ground-truth benchmark curves
│   ├── aeroport_sar/                  # P1 — Sub-Project A2
│   │   ├── __init__.py
│   │   ├── adapters/
│   │   │   ├── adsb_lol.py            # adsb.lol targeted traces (>= 2023-11-19, <= 25 MB cap)
│   │   │   ├── sentinel1_rtc.py       # Microsoft Planetary Computer (sentinel-1-rtc linear gamma0)
│   │   │   └── open_meteo_era5.py     # ERA5 hourly precip/snow/temp dry-tarmac gate
│   │   ├── engine.py                  # 100% cov: ADS-B flow stats + separate SAR linear-power Z-score
│   │   └── plots.py                   # Dual-panel orthogonal plots (NO blended score)
│   └── orbital_cli/
│       ├── __init__.py
│       └── main.py                    # `benchmark-a1`, `atlas-scan`, `run-a1`, `run-a2`
├── tests/
│   ├── test_geometry.py
│   ├── test_pyrosmelt_engine.py
│   ├── test_pyrosmelt_adapters_mock.py
│   ├── test_aeroport_engine.py
│   └── test_aeroport_adapters_mock.py
├── data_cache/
├── diagnostics/
└── output/
```

## 2. `pyproject.toml` Specification (NO `source_pkgs`!)
- Python `>=3.11`; `src/` layout exposing `orbital_core`, `pyrosmelt`, `aeroport_sar`, `orbital_cli`.
- Runtime deps: `pydantic>=2.6`, `pyyaml>=6.0`, `numpy>=1.26`, `scipy>=1.12`, `pandas>=2.2`, `pyarrow>=15.0`, `shapely>=2.0`, `pyproj>=3.6`, `rasterio>=1.3.9`, `pystac-client>=0.7.5`, `planetary-computer>=1.0.0`, `httpx>=0.27`, `matplotlib>=3.8`.
- Dev deps: `pytest>=8.0`, `pytest-asyncio>=0.23`, `pytest-cov>=5.0`.
- **Mandatory `[tool.coverage.run]`**:
  ```toml
  [tool.pytest.ini_options]
  pythonpath = ["src"]
  asyncio_mode = "auto"

  [tool.coverage.run]
  branch = false
  ```
  (NEVER add `source_pkgs` — it drags CLI/plot files into `--cov-fail-under=100`.)

## 3. Core Pydantic v2 Contracts (`src/orbital_core/models.py`)
1. `LowMidHighRange(low: float, mid: float, high: float)`: Validates `math.isfinite` and `low <= mid <= high` (tol `1e-9`).
2. `EquityPeriod(effective_from: date, effective_to: date | None, equity_share: float [0.0..1.0])` + `resolve_equity_share(schedule, on_date) -> float`.
3. `ObservabilityTier = Literal["TIER_1_SWIR_CLEAR", "TIER_2_SO2_AUGMENTED", "TIER_3_DARK_ENCLOSED_BLINDSPOT"]`.
4. `SensorObservationBase`: `site_id: str`, `event_time_utc: datetime`, `knowledge_time_utc: datetime`, `generated_at_utc: datetime`, `source_attribution: str`, `is_valid: bool`, `warnings: list[str]`.
5. `DualSeriesA2Output`: Stores **`adsb_flow_series: list[AdsbDailyFlow]`** and **`sar_stock_series: list[SarPassZScore]`** as strictly separate fields (NO merged field permitted).

## 4. `orbital_core` Geometry & Cloud Windowing (`100%` Coverage)
- `determine_utm_crs(lon, lat) -> CRS`
- `erode_geometry_meters(geom_wgs84: Polygon | MultiPolygon, erosion_m: float = 30.0) -> tuple[Polygon | MultiPolygon, float]`
- `compute_sar_polygon_enl_and_se_db(net_area_m2, cell_area_m2=459.0, single_pixel_enl=4.4) -> tuple[float, float]`
  - $\text{ENL}_{\text{poly}} = 4.4 \times (\text{net\_area\_m2} / 459.0)$, $\sigma_{\text{speckle, dB}} = 4.3429448 / \sqrt{\text{ENL}_{\text{poly}}}$ (gate: `ENL >= 600.0`, i.e., `net_area_m2 >= 62,600 m²`).
- `build_annular_ring_meters(core_wgs84, inner_m=100.0, outer_m=400.0) -> Polygon`
- `compute_forward_azimuth_deg(lon1, lat1, lon2, lat2) -> float` (compass bearing `[0, 360)` plant $\to$ monitor).
- `is_monitor_downwind(plant_to_monitor_bearing_deg, met_wind_from_deg, half_cone_deg=30.0) -> bool`:
  - `plume_to_deg = (met_wind_from_deg + 180.0) % 360.0`
  - Returns `abs(((plume_to_deg - plant_to_monitor_bearing_deg + 180.0) % 360.0) - 180.0) <= half_cone_deg`.
- `stac_window.py`: Sets `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR`, `GDAL_HTTP_MERGE_CONSECUTIVE_RANGES=YES`, `CPL_VSIL_CURL_ALLOWED_EXTENSIONS=.tif,.tiff`; ALWAYS reprojects WGS84 geometry to `src.crs` before `rasterio.windows.from_bounds(..., boundless=True)`.

## 5. Sub-Project A1 (`pyrosmelt`) Technical Design (`P0`)
- **Sentinel-2 L2A (`sentinel2_swir.py`)**: Reads ONLY `swir22 (B12)`, `swir16 (B11)`, `nir08 (B8A)`, `scl`. Checks `earthsearch:boa_offset_applied` and `s2:processing_baseline >= 4.0` to apply `-0.1` offset exactly once. Evaluates `SCL in {4, 5, 6} >= 0.85` strictly on `[100m, 400m]` annular ring (never over glowing `hot_core`).
- **Historical vs. Live $\text{SO}_2$ Separation**:
  - `epa_aqs_so2.py`: Streams `https://aqs.epa.gov/aqsweb/airdata/hourly_42401_{YEAR}.zip`, immediately filters to target `State Code` + `County Code` FIPS (`04-007`, `04-021`, `18-127`, `39-035`, `26-163`), caches `<2 MB` Parquet under `data_cache/`. Explicit metadata flag: `is_archival_lagged=True`.
  - `eea_so2.py`: Queries EEA Up-To-Date hourly $\text{SO}_2$ endpoint/Parquet for Spain (`Huelva`, `Avilés/Gijón`). Logs HTTP quirks in `DIAGNOSTICS.md` without halting optical reads.
  - `airnow_live.py`: Queries `EPA AirNow API` using `os.getenv("AIRNOW_API_KEY")`. If unset, logs warning and returns `is_valid=False` cleanly.
  - `noaa_asos_wind.py`: Pulls nearest-airport hourly `wind_speed_10m` and `wind_direction_10m` (primary NOAA ASOS/ISD, fallback cached Open-Meteo ERA5 hourly wind).
- **Deterministic Thermal + Wind-Gated $\text{SO}_2$ Engine (`pyrosmelt/engine.py`, 100% cov)**:
  - $\text{TAI}_t = \max_{i \in \text{core}} \frac{\rho_{\text{B12}} - \rho_{\text{B8A}}}{\rho_{\text{B12}} + \rho_{\text{B8A}}}$; optical firing score $s_{\text{opt},t} \in [0, 1]$ (`0.0` at $\text{TAI} \le 0.08$, `1.0` at $\text{TAI} \ge 0.32$ and $\text{B12}_{\text{peak}} \ge 0.35$, linear ramp between).
  - Midnight-safe PIT lookup: On UTC day `d`, evaluate latest `obs` with `knowledge_time_utc <= 23:59:59Z(d)`; treat `staleness_days <= 1` as fresh so Americas afternoon passes (`18:00 UTC + 6h`) are never orphaned.
  - Priority order (conditional state-space observation operators, NO arbitrary static blend):
    1. Fresh `Sentinel-2 SWIR` (`staleness <= 1d`): anchors `mid = s_opt`, `[mid - 0.05, mid + 0.05]`.
    2. Fresh nighttime `VIIRS` (`staleness <= 1d`, `FRP >= 1.5 MW`): `mid = max(prev_mid, 0.85)`, `[max(prev_low, 0.70), 1.0]`.
    3. Cloud-gap / enclosed-roof downwind convective $\text{SO}_2$ (`09:00–17:00` local solar time, `wind_speed >= 1.5 m/s`, `±30°` downwind cone, `>= 4` valid hours in trailing 7d, subtracting upwind `>90°` background median): Kalman update `mid = 0.75 * prev_mid + 0.25 * s_so2`, `[max(0, mid - 0.15), min(1, mid + 0.15)]`.
    4. Unobserved gap: drift `mid = 0.98 * prev_mid + 0.02 * 0.80`, widen `[prev_low - 0.06, prev_high + 0.04]`.
  - Daily equity-weighted quarterly aggregation using `resolve_equity_share(schedule, d)` (`FCX_GRESIK_PT_SMELTING`: `0.1926` through `2024-06-29`, `0.3218` from `2024-06-30`).
- **Config YAML Anchor Values (`config/a1_ground_truth_events.yaml`)**:
  - `MT_ASTURIAS_BF_B` (`43.5554, -5.9045`, `2025-06-01..2026-05-01`), `CLF_BURNS_HARBOR_BFC` (`41.6300, -87.1450`, `2026-12-01..2026-12-30`), `CLF_CLEVELAND_C6`, `CLF_DEARBORN_BF`, `FCX_MIAMI_AZ`, `ASARCO_HAYDEN_AZ`, `FCX_ATLANTIC_HUELVA`, `FCX_GRESIK_PT_SMELTING`.

## 6. Sub-Project A2 (`aeroport_sar`) Technical Design (`P1`)
- **`adsb_lol.py` (Primary Clean Flow Series)**:
  - Hard-enforce `date >= 2023-11-19` (`adsblol/globe_history` archive inception; earlier dates return `available=False` with warning).
  - Query targeted airport hubs (`KRNT`, `KPAE`, `KBFI`, `KMWH`) and Boeing ferry/test callsigns (`BOE*`) with a strict `<= 25 MB` HTTP payload cap (never download full-globe multi-GB tarballs).
  - Classify & count daily/rolling-14d test flights vs airline delivery ferry departures (`LowMidHighRange` uncertainty bands for partial receiver coverage if applicable).
- **`sentinel1_rtc.py` + `open_meteo_era5.py` (Separate Static Stock Series)**:
  - Runs `2017-01-01` onward (except `TSLA_GIGA_TEXAS_LOT`: `2022-07-01`).
  - Erode aprons inward `25–30 m`; enforce `ENL >= 600`; reject passes failing 6h dry-surface ERA5 gate (`precip <= 0.5 mm`, `snow == 0`, `temp >= 1.0 °C`).
  - Average strictly in **linear power $\gamma^0_{\text{VV}}$** before converting to dB; compute expanding PIT Z-score within identical `(site_id, orbit_state, relative_orbit)`.
- **Dual-Series Output (`plots.py`)**: Two vertically stacked panels — Panel 1: clean `ADS-B` test/delivery flights (`>= 2023-11-19`); Panel 2: `Sentinel-1 SAR` apron storage Z-score (`>= 2017-01-01`). **Zero fused/mixed index.**
