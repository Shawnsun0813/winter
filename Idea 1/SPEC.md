# SPEC.md — Product & Empirical Specification (`orbital_lab` v2.0)

## 1. Problem Statement ("The What & Why")
Commercial satellite intelligence terminals for heavy metals and industrial production cost `\$50,000–\$150,000/yr`, obscure facility-level blind spots (enclosed flash-smelter roofs, tropical cloud decks, winter Great Lakes overcast), and conflate optical proxies with operational ground truth.

**`orbital_lab` (v2.0)** builds a reproducible, zero/low-cost, open-data **Space + Ground Multi-Sensor Physical Fundamentals Engine** with two strictly isolated sub-projects:
- **Sub-Project A1 (`pyrosmelt` — P0)**: Global steel blast furnace & primary copper smelter observability atlas (`40–50` plants, excluding mainland China) fusing `Sentinel-2 SWIR (2190nm)` + `NASA FIRMS VIIRS (375m nighttime FRP)` with **wind-gated ground fence-line hourly $\text{SO}_2$** (`EPA AQS` + `EEA UTD` for history; `EPA AirNow API` for live/recent).
- **Sub-Project A2 (`aeroport_sar` — P1)**: Boeing direct-delivery & storage hubs (`RNT`, `PAE`, `BFI`, `MWH`), `TSLA` Austin outbound lot, and `PORT_ZEEBRUGGE` Ro-Ro export yard, reporting **two strictly separate orthogonal series**: (1) clean terrestrial `1090 MHz ADS-B` delivery/test flight flow (`adsb.lol`, `>= 2023-11-19`) and (2) `Sentinel-1 RTC` C-band SAR static apron backscatter (`>= 2017-01-01`).

## 2. Target Universe & Denominators
- **A1 Wide Atlas (`config/a1_global_atlas.yaml`)**: `40–50` major steel blast furnaces (`Global Energy Monitor` Global Blast Furnace Tracker, `CC BY 4.0`) and primary copper smelters (`USGS Open-File Report 03-075` / Mineral Facilities, public domain) across North America, South America, Europe, Japan/Korea, India, Indonesia, Australia, and Africa. **Strictly exclude mainland China.**
- **A1 Deep Ground-Truth Benchmark Cohort (`config/a1_ground_truth_events.yaml`)**:
  1. `MT_ASTURIAS_BF_B` (ArcelorMittal Asturias BF-B at Gijón (Veriña), Spain, `43.5246°N, -5.7358°W`; corrected 2026-12-31 from the Avilés works, see `DIAGNOSTICS.md` 2.1): `2025-06-01` to `2026-05-01` — test whether SWIR/VIIRS/EEA $\text{SO}_2$ detected failed restarts prior to the February 2026 official announcement.
  2. `CLF_BURNS_HARBOR_BFC` (Cleveland-Cliffs Burns Harbor BF-C, IN, `41.6300°N, -87.1450°W`, FIPS `18-127`): `2026-12-01` to `2026-12-30` — post-`2026-12-18` molten iron leak.
  3. `CLF_CLEVELAND_C6` (OH, FIPS `39-035`): `2024-09-15` to `2025-06-30` idle $\to$ July 2025 restart.
  4. `CLF_DEARBORN_BF` (MI, FIPS `26-163`): `2025-07-18` indefinite idle.
  5. `FCX_MIAMI_AZ` (AZ, FIPS `04-007`): Q1 2025 major turnaround (`\$73M` charge) vs 2022 full-capacity baseline.
  6. `ASARCO_HAYDEN_AZ` (AZ, FIPS `04-007` / `04-021`): US copper smelter $\text{SO}_2$ fence-line cross-check.
  7. `FCX_ATLANTIC_HUELVA` (Spain): Q2 2022 78-day turnaround & Sept–Oct 2024 17-day maintenance (modern enclosed flash-smelter benchmark).
  8. `FCX_GRESIK_PT_SMELTING` (Indonesia): May–July 2023 72-day tie-in shutdown + look-through equity transition (`0.1926` through `2024-06-29` $\to$ `0.3218` from `2024-06-30`).
- **A2 Target Sites (`config/a2_aprons.yaml`)**: `BA_MOSES_LAKE_STORAGE` (`KMWH`), `BA_RENTON_RAMP` (`KRNT`), `BA_PAINE_FIELD_EVERETT` (`KPAE`, ADS-B flow + optional SAR if `ENL >= 600`), `BA_BOEING_FIELD` (`KBFI`, ADS-B flow), `TSLA_GIGA_TEXAS_LOT` (`operational_start_date: 2022-07-01`), `PORT_ZEEBRUGGE_ICO_RORO`.

## 3. Scope Split: `P0` vs `P1`
| Tier | Component | Deliverable | Blocking Rule |
| :--- | :--- | :--- | :--- |
| **`P0` (Build First)** | `orbital_core` + `pyrosmelt` (A1) | `output/a1_observability_matrix.csv`, `output/a1_ground_truth_curves.png`, `output/a1_quarterly_signals.yaml` | Must finish and pass 100% engine tests before `P1` starts. |
| **`P1` (Build Second)** | `aeroport_sar` (A2) | `output/a2_adsb_flow_series.parquet`, `output/a2_sar_stock_series.parquet`, `output/a2_dual_series_tearsheet.png` | Isolated from `P0`. Pre-`2023-11-19` ADS-B absence is expected & documented, never fatal. |

## 4. Explicit Non-Goals (Forbidden Changes)
- Do NOT pivot to data centers, retail permits, residential housing, or unrelated sectors.
- Do NOT shrink the `40–50` plant atlas to only visible North American steel plants.
- Do NOT blend `A1` heat/gas signals with `A2` aerospace/auto signals.
- Do NOT blend clean `ADS-B` departure counts with noisy `Sentinel-1 SAR` radar backscatter.
- Do NOT download full satellite scenes or multi-GB global `adsb.lol` tarballs.
- Do NOT include mainland China plants, indoor EAF steel mini-mills (`Nucor`, `STLD`), or franchised-dealer automakers (`Ford`, `GM`, `Stellantis`).

## 5. Verifiable Acceptance Criteria (*Given / When / Then*)

1. **Zero-Drop Atlas Stratification**:
   - *Given* the `40–50` non-China plant registry in `config/a1_global_atlas.yaml`,
   - *When* `python -m orbital_cli atlas-scan` runs,
   - *Then* `output/a1_observability_matrix.csv` contains **100% of input plants** (zero silently dropped rows), each assigned to `TIER_1_SWIR_CLEAR`, `TIER_2_SO2_AUGMENTED`, or `TIER_3_DARK_ENCLOSED_BLINDSPOT` with clear-sky pass count, `TAI_P90`, ground $\text{SO}_2$ distance, and `source_attribution`.
2. **Ground-Truth Benchmarks Executed**:
   - *Given* `Avilés BF-B (2025-06-01..2026-05-01)` and `Burns Harbor BF-C (2026-12-01..2026-12-30)`,
   - *When* the A1 benchmark runner executes,
   - *Then* actual overpass timestamps, clear-sky counts, wind-gated $\Delta\text{SO}_2$ readings (where station exists), and `LowMidHighRange` utilization series are written to `output/a1_ground_truth_curves.png` and logged in `DIAGNOSTICS.md`.
3. **Historical vs. Live $\text{SO}_2$ Integrity**:
   - *Given* US historical backtest dates vs recent 30-day live dates,
   - *When* `pyrosmelt` requests $\text{SO}_2$,
   - *Then* historical dates query `EPA AQS` (`hourly_42401_{YEAR}.zip`) cached to `<2 MB` Parquet, live dates query `EPA AirNow API` (with graceful `is_valid=False` warning if `AIRNOW_API_KEY` is unset), and readings pass strictly when downwind within `±30°` and `wind_speed >= 1.5 m/s`.
4. **A2 Dual-Series Orthogonal Separation**:
   - *Given* Boeing hub data spanning `2017-01-01` onward,
   - *When* `aeroport_sar` outputs data and charts,
   - *Then* `ADS-B` flight departures (`>= 2023-11-19`) and `Sentinel-1 SAR` same-orbit Z-scores (`>= 2017-01-01`, `ENL >= 600`) are stored and plotted as **two completely separate series** with zero combined hybrid score.
5. **100% Deterministic Engine Coverage & Offline Adapter Mocks**:
   - *Given* offline unit & mock tests,
   - *When* `pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov-report=term-missing --cov-fail-under=100` runs,
   - *Then* coverage equals exactly `100%` with zero failures.
