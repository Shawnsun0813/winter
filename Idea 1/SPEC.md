# SPEC.md — Product & Empirical Specification (`orbital_lab` v2.5)

## 1. Problem Statement ("The What & Why")
Commercial satellite intelligence terminals for heavy metals and industrial production cost `$50,000–$150,000/yr`, obscure facility-level blind spots (enclosed flash-smelter roofs, tropical cloud decks, winter Great Lakes overcast), and conflate optical proxies with operational ground truth.

**`orbital_lab` (v2.5)** builds a reproducible, `<$5/mo` open-data **Space + Ground Multi-Sensor Physical Fundamentals Engine** with two strictly isolated sub-projects:
- **Sub-Project A1 (`pyrosmelt` — P0)**: Global non-China steel blast furnace & primary copper smelter atlas (`40–50` plants) fusing `Sentinel-2 SWIR (2190 nm)` + `NASA FIRMS VIIRS (375 m)` + **wind-gated ground fence-line hourly SO2** (`EPA AQS`, `EPA AirNow`, `EEA UTD`) + **statutory event anchors** (State 24h Excess Emission Reports, WARN Act) inside a **1D Kalman state-space filter**, integrating time-varying equity `e_{i,p}(t)` and nameplate capacity `K_p / 365` into quarterly issuer equity tonnage (`CLF`, `FCX`, `SCCO`) cross-checked against Earth-i SAVANT monthly macro indices.
- **Sub-Project A2 (`aeroport_sar` — P1)**: Boeing Washington hubs (`RNT`, `PAE`, `BFI`, `MWH`), `TSLA` Austin outbound lot, and `PORT_ZEEBRUGGE` Ro-Ro export terminal, publishing **two strictly unblended primary series** — (1) daily terrestrial `1090 MHz ADS-B` test/delivery outflow (`>= 2023-11-19`) + Zeebrugge port-call/AIS draft outflow and (2) `Sentinel-1 RTC` C-band SAR static stock (`>= 2017-01-01`, `ENL >= 600`) — plus a **separate conservation diagnostic layer** (`I_t = I_{t-1} + P_t - O_t`) to detect ramp bottlenecks and port inventory pileups.

## 2. Target Universe & Benchmarks
- **A1 Wide Atlas (`config/a1_global_atlas.yaml`)**: `40–50` non-China steel blast furnaces (GEM, `CC BY 4.0`) and primary copper smelters (USGS OFR 03-075), every row carrying `nameplate_capacity_tpy` (`K_p`) and `issuer_ticker` where publicly listed.
- **A1 Ground-Truth Cohort (`config/a1_ground_truth_events.yaml`)**: `MT_ASTURIAS_BF_B` (`43.52463, -5.73583` Gijón/Veriña), `CLF_BURNS_HARBOR_BFC`, `CLF_CLEVELAND_C6`, `CLF_DEARBORN_BF`, `FCX_MIAMI_AZ`, `ASARCO_HAYDEN_AZ`, `FCX_ATLANTIC_HUELVA`, `FCX_GRESIK_PT_SMELTING` (equity `0.1926 -> 0.3218` on `2024-06-30`).
- **A2 Target Sites (`config/a2_aprons.yaml`)**: `BA_MOSES_LAKE_STORAGE` (`KMWH`), `BA_RENTON_RAMP` (`KRNT`), `BA_PAINE_FIELD_EVERETT` (`KPAE`), `BA_BOEING_FIELD` (`KBFI`), `TSLA_GIGA_TEXAS_LOT` (`>= 2022-07-01`), `PORT_ZEEBRUGGE_ICO_RORO`.

## 3. Scope Split: `P0` vs `P1` (Build Sequencing Only — Both Mandatory)
| Tier | Component | Mandatory Deliverables | Blocking Rule |
| :--- | :--- | :--- | :--- |
| **`P0` (Build First)** | `orbital_core` + `pyrosmelt` (A1) | `output/a1_observability_matrix.csv`, `output/a1_ground_truth_curves.png`, `output/a1_quarterly_signals.yaml` (with `equity_production_tonnes`), `output/a1_savant_crosscheck.csv` | Must pass 100% engine coverage + A1 empirical gates before P1 starts. |
| **`P1` (Build Second)** | `aeroport_sar` (A2) | `output/a2_adsb_flow_series.parquet`, `output/a2_sar_stock_series.parquet`, `output/a2_zeebrugge_ais_series.parquet`, `output/a2_conservation_diagnostics.parquet`, `output/a2_dual_series_tearsheet.png` | Isolated from P0. Must pass 100% coverage + A2 empirical delivery-recall & conservation gates. |

## 4. Explicit Non-Goals (Forbidden Changes)
- Do NOT shrink the `40–50` non-China plant atlas or drop blind-spot plants.
- Do NOT blend `A1` and `A2`, or merge `ADS-B` and `SAR` into a single primary index.
- Do NOT include mainland China plants, indoor EAF mini-mills (`Nucor`, `STLD`), or franchised-dealer automakers (`Ford`, `GM`, `Stellantis`).
- Do NOT replace Kalman state-space filtering with `if/else` priority overwrites, or downsample `ADS-B` to 1-in-5 day snapshots.

## 5. Verifiable Acceptance Criteria (*Given / When / Then*)

1. **Zero-Drop Atlas & Desert-False-Alarm Hygiene**:
   - *Given* `40–50` non-China plants in `config/a1_global_atlas.yaml`,
   - *When* `atlas-scan` runs,
   - *Then* `output/a1_observability_matrix.csv` retains 100% of rows with 4-gate hot-pixel filtering (`TAI`, `B12`, `NHI_SWIR`, ring contrast), tier labels, and `nameplate_capacity_tpy`.
2. **True Kalman State-Space + Statutory Anchors + Equity Tonnage**:
   - *Given* clear S2 passes, VIIRS detections, wind-gated SO2, and statutory outage events (`a1_statutory_events.yaml`),
   - *When* `pyrosmelt/engine.py` runs,
   - *Then* every daily row records posterior `(z_mean, z_var, kalman_gain)` (strictly widening `z_var` on unobserved days and narrowing on observations), statutory outages pin single-day shutdowns, and `output/a1_quarterly_signals.yaml` outputs non-null `equity_production_tonnes: LowMidHighRange` for `CLF`, `FCX`, and `SCCO` alongside `output/a1_savant_crosscheck.csv`.
3. **Daily ADS-B Delivery Recall + Zeebrugge AIS + Conservation Diagnostics**:
   - *Given* `adsb.lol` daily archives (`>= 2023-11-19`) and Zeebrugge Ro-Ro berth/AIS records,
   - *When* `run-a2` executes,
   - *Then* `ADS-B` runs on **every available day** (zero 1-in-5 day skipping), 2025 Washington delivery recall meets empirical bounds (`>= 40` flights captured or `[!] BLOCKED`), `a2_sar_stock_series.parquet` stays strictly unblended from `a2_adsb_flow_series.parquet`, and `a2_conservation_diagnostics.parquet` reports stock-flow residuals `r_t`.
4. **Dual Gate Sign-Off**:
   - `pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov=aeroport_sar.conservation --cov-report=term-missing --cov-fail-under=100` passes `100%`, AND `python -m orbital_cli verify-gates` exits `0`.

## 6. Research Validation Roadmap (Empirical Finance Discipline)
- **Stage 1 (Physical Purification & Background Differencing)**: Lock furnace coordinates, 4-gate optical + annular `[100m, 400m]` background differencing, and 1D Kalman state-space before any financial aggregation.
- **Stage 2 (Two-Stage Fundamental Nowcasting — Xue et al. 2026 JFQA)**: Compute quarterly equity-production YoY (`DAR_q`) and validate predictive power against historical reported quarterly production of `CLF`, `FCX`, and `SCCO` (`output/a1_nowcasting_validation.csv`) BEFORE evaluating equity returns.
- **Stage 3 (Event-Study Parallel Trends & Directional Port Check)**: Verify pre-outage baseline stability on statutory outage benchmarks; interpret `PORT_ZEEBRUGGE` SAR stock strictly alongside AIS/berth outflow to separate export boom from port congestion (negative trade signal).
- **Stage 4 (Horizon Discipline)**: Frame A1/A2 outputs strictly as 1–2 quarter earnings/event signals focused on low-coverage or sudden-outage regimes.
