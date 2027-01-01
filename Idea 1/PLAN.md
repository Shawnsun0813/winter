# PLAN.md — Technical Architecture & Data Contracts (`orbital_lab` v2.5)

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
│   ├── engine_params.yaml             # Kalman (Q, R_swir, R_viirs, R_so2), 4-gate optical params, A2 params
│   ├── a1_global_atlas.yaml           # 40-50 non-China GEM + USGS plants WITH nameplate_capacity_tpy & issuer_ticker
│   ├── a1_ground_truth_events.yaml    # 8 benchmark plants (Gijon 43.52463,-5.73583) + equity schedules + K_p
│   ├── a1_statutory_events.yaml       # State 24h Excess Emission Reports + WARN Act single-day anchors
│   ├── a1_savant_reference.yaml       # Earth-i SAVANT free monthly macro dispersion index benchmarks
│   ├── a1_detection_baseline.yaml     # Known-running days 2021-2022 behind the detection rates
│   ├── a1_reported_production.yaml    # 10-K and 10-Q smelter output 2023-2026, read only by the out-of-sample check
│   └── a2_aprons.yaml                 # KMWH, KRNT, KPAE, KBFI, TSLA Austin, PORT_ZEEBRUGGE (ICO)
├── src/
│   ├── orbital_core/
│   │   ├── env.py, http_client.py, models.py, geometry.py, stac_window.py
│   ├── pyrosmelt/                     # P0 — Sub-Project A1
│   │   ├── adapters/
│   │   │   ├── sentinel2_swir.py      # Element84 Earth Search (B12/B11/B8A/SCL, no double -0.1 offset)
│   │   │   ├── nasa_firms.py          # NASA FIRMS VIIRS 375m (flags BLOCKED if NASA_FIRMS_MAP_KEY unset)
│   │   │   ├── epa_aqs_so2.py         # Archival EPA AirData hourly_42401_{YEAR}.zip (<2MB Parquet cache)
│   │   │   ├── airnow_live.py         # Live EPA AirNow API (flags BLOCKED if AIRNOW_API_KEY unset)
│   │   │   ├── eea_so2.py             # EU EEA E1a/UTD hourly SO2 (UTC+1 -> UTC)
│   │   │   ├── noaa_asos_wind.py      # NOAA ASOS/IEM hourly wind (Open-Meteo fallback)
│   │   │   ├── statutory_events.py    # State 24h Excess Emission & WARN Act outage parser/ingestor
│   │   │   └── savant_benchmark.py    # Earth-i SAVANT monthly macro index loader & correlation check
│   │   ├── engine.py                  # 100% cov: 4-gate optical + 1D Kalman state-space + equity tonnage
│   │   └── plots.py
│   ├── aeroport_sar/                  # P1 — Sub-Project A2
│   │   ├── adapters/
│   │   │   ├── adsb_lol.py            # Daily (>= 2023-11-19) full-day geofenced trace streaming (NO 1-in-5 skip)
│   │   │   ├── sentinel1_rtc.py       # Planetary Computer S1 RTC linear gamma0 (ENL >= 600)
│   │   │   ├── open_meteo_era5.py     # ERA5 precip/snow/lying-snow/temp dry gate
│   │   │   └── zeebrugge_ais.py       # Port of Antwerp-Bruges Ro-Ro berth calls / coastal VHF AIS draft delta
│   │   ├── engine.py                  # 100% cov: Unblended ADS-B flow + separate SAR dB/Z-score
│   │   ├── conservation.py            # 100% cov: Separate stock-flow residual r_t = ΔI_t - (P_hat_t - O_t)
│   │   └── plots.py
│   └── orbital_cli/
│       ├── main.py, a2.py, verify_gates.py  # `benchmark-a1`, `atlas-scan`, `run-a1`, `run-a2`, `verify-gates`
└── tests/
```

## 2. `pyproject.toml` Specification (NO `source_pkgs`!)
- Python `>=3.11`; `src/` layout; `[tool.coverage.run]` sets `branch = false` only (NEVER `source_pkgs`).

## 3. Core Pydantic v2 Contracts (`src/orbital_core/models.py`)
1. `LowMidHighRange(low, mid, high)` (`low <= mid <= high`, finite).
2. `EquityPeriod(effective_from, effective_to, equity_share)` + `resolve_equity_share`.
3. `SensorObservationBase`: `site_id`, `event_time_utc`, `knowledge_time_utc`, `generated_at_utc`, `source_attribution`, `is_valid`, `warnings`.
4. `DailyUtilization` (extended): adds `z_var: float`, `kalman_gain: float`, `statutory_anchor_flag: bool`.
5. `QuarterlySignal` (extended): adds `nameplate_capacity_tpy: float`, `equity_production_tonnes: LowMidHighRange`, `issuer_ticker: str | None`.
6. `DualSeriesA2Output`: keeps `adsb_flow_series` and `sar_stock_series` strictly separate (extra fields forbidden); `ConservationDiagnosticRow` lives in its own output table.

## 4. Sub-Project A1 (`pyrosmelt`) Mathematical Upgrade (`100%` Coverage)
- **4-Gate Optical Detector**: A 20 m pixel is hot iff `TAI >= 0.32`, `B12 >= 0.35`, `NHI_SWIR = (B12 - B11)/(B12 + B11) >= 0.30`, and `B12 - P90(ring B12) >= 0.10`. Mask clouds strictly on `[100m, 400m]` ring (`SCL in {4,5,6} >= 0.85`).
- **1D Scalar Kalman State-Space Filter (`step_kalman`)**:
  - Prediction step each day: $z_{t|t-1} = z_{t-1|t-1}$, $P_{t|t-1} = \min(P_{\max},\, P_{t-1|t-1} + Q)$.
  - Measurement update (applied sequentially for each valid fresh observation on day $t$, NEVER static `if/else` box overwrite). Changed on 2026-12-31 with the owner's approval: the observation equation now carries a detection rate per process class.
    $$y_{m,t} = b_m + H_m\, z_t + v_{m,t}, \qquad H_m = p^{\text{det}}_m - p^{\text{false}}_m, \quad b_m = p^{\text{false}}_m$$
    $$K_t = \frac{H_m \tilde P_t}{H_m^2 \tilde P_t + R_{m,t}}, \quad z_{t|t} = \text{clip}_{[0,1]}\big(z_{t|t-1} + K_t (y_{m,t} - b_m - H_m z_{t|t-1})\big), \quad P_{t|t} = P_{t|t-1}\Big(1 - \frac{H_m^2 \tilde P_t}{H_m^2 \tilde P_t + \max(R_{m,t}, R_m)}\Big)$$
  - **SO2, VIIRS, statutory notices**: $\tilde P_t = P_{t|t-1}$ and $R_{m,t} = R_m$, the textbook case.
  - **Clear Sentinel-2 pass** (asymmetric): $y = 1$ if any pixel passes the 4-gate detector, else $0$. With $n$ days since the last reading,
    $$\tilde P_t = \min\big(P_{t|t-1},\; z(1-z) + nQ\big), \qquad R_{\text{SWIR},t} = z\,p^{\text{det}}(1-p^{\text{det}}) + (1-z)\,p^{\text{false}}(1-p^{\text{false}}), \qquad z = z_{t|t-1}$$
    An on/off plant cannot vary more than $z(1-z)$ around $z$, and chance decides part of every yes/no reading. So one cold pass over a running plant is weak evidence, repeated cold passes push the estimate to a stop, and one hot pass over a stopped plant is strong evidence. The form was chosen on synthetic plants, by distance to the exact two-state Bayes answer, before any company report was compared.
  - **SO2**: same equation with the average reading on running and stopped days as $p^{\text{det}}$ and $p^{\text{false}}$, and fixed $R_{\text{SO2}}$. A monitor whose two averages differ by less than `so2.min_contrast` cannot see a stop, and its readings are logged but not used (Huelva). **VIIRS and statutory notices**: $H = 1$, $b = 0$.
  - **Night fires that stay away** (weak evidence of a stop). Added on 2027-01-01 with the owner's approval. Let $s_t$ be the number of silent nights in a row. A fire of `viirs_min_frp_mw` or more sets it back to 0. A night counts as silent only if at least `min_satellites` satellites delivered data for the region, because no data is not the same as no fire; other nights are skipped.
    $$s_t \le S_p:\ \text{no reading}, \qquad s_t > S_p:\ y = 0,\; H = 1,\; b = 0,\; R = (S_p + 1)\,R_{\text{VIIRS}}$$
    1. One silent night, or any streak that clouds caused while the plant was known to run, changes nothing. $S_p$ is the longest silent streak on the known-running days of 2021-2022 (`night_fire_silence` in `config/engine_params.yaml`, Miami: 15). It is a value per plant, because cloud is local. NEVER fit it to 2023 or later, or to production figures.
    2. Each daily reading looks back over the same $S_p + 1$ nights, so its noise is multiplied by that number, as for SO2. A full extra window of silence then weighs as much as one VIIRS reading.
    3. It applies only to a plant that shows fires on at least 0.30 of its running days, has no neighbouring furnace in the same pixels, and has known-running days in 2021-2022 to measure $S_p$ on. Today that is Miami alone.
    4. Silence is not a look at the plant: it does not reset $n$ in the Sentinel-2 formula above.
  - Base noise stays ordered: $R_{\text{SWIR}} < R_{\text{VIIRS}} < R_{\text{SO2}}$ in `config/engine_params.yaml`. Because the variance shrinks with $\max(R_{m,t}, R_m)$, $\tilde P \le P$ and $H \le 1$, the posterior variance is never smaller than under the old formula: the range is not narrowed artificially.
  - **Calibration lock for `detection`** (`config/a1_detection_baseline.yaml`, `orbital_cli calibrate-detection`):
    1. $p^{\text{det}}$ comes only from the share of hot passes among clear passes in 2021-2022, on days when the unit was publicly known to run. One vote per unit, one value per process class, never per plant.
    2. $p^{\text{false}}$ is the empty-ground alarm rate already measured in P0.5 (0.013, `DIAGNOSTICS.md` 2.3).
    3. NEVER fit any of them to company production figures. They are frozen before the 2023-2025 reports are compared (`config/a1_reported_production.yaml`, `orbital_cli check-reports`).
    4. Units below the optics gate (enclosed roofs such as Gresik) get no optical reading, so their range stays $[0, 1]$.
  - Statutory outage anchor (`a1_statutory_events.yaml`, e.g., Excess Emission shutdown or WARN Act idle date): applies high-precision observation $y = 0.0$ with $R_{	ext{stat}} \ll R_{	ext{SWIR}}$ on the exact filing date.
  - Uncertainty band: `low = clip(z - k * sqrt(P))`, `mid = z`, `high = clip(z + k * sqrt(P))` (`k = 1.645` for 90% interval).
- **Quarterly Equity Production Tonnage**:
  $$	ext{Prod}_{i,q} = \sum_{p \in i} \sum_{t \in q} e_{i,p}(t) \cdot rac{K_p}{365.25} \cdot z_{p,t}$$
  computed across `[low, mid, high]` and rolled up by `(issuer_ticker, quarter)` for `CLF`, `FCX`, `SCCO`, then cross-checked against `a1_savant_reference.yaml` in `output/a1_savant_crosscheck.csv`.

## 5. Sub-Project A2 (`aeroport_sar`) Technical Upgrade (`100%` Coverage)
- **Full-Daily Geofenced ADS-B (`adsb_lol.py`)**:
  - Iterate **every calendar day** (`>= 2023-11-19`) rather than 1-in-5 day sparse sampling.
  - Stream/filter daily archive traces strictly inside the Washington Boeing geofence (`46.8..48.2°N, -122.8..-119.0°W`) and Boeing/airline-delivery aircraft list, caching compact daily Parquet (`<200 KB/day`) under `data_cache/adsb_daily/`.
  - Must capture full daily ground-to-air departures from `KBFI`, `KPAE`, `KRNT`, `KMWH` (empirical gate: 2025 captured WA deliveries `>= 40`, not 3).
- **Zeebrugge Port-Call / AIS Outflow (`zeebrugge_ais.py`)**:
  - Ingest public Ro-Ro vessel calls / coastal AIS draft deltas at `PORT_ZEEBRUGGE_ICO_RORO` into `output/a2_zeebrugge_ais_series.parquet` (explicit `[!] BLOCKED` if live endpoint requires paid key, never silently dropped).
- **Separate Conservation Residual (`aeroport_sar/conservation.py`)**:
  - Compute rolling 14-day / 30-day stock change $\Delta I_t^{	ext{SAR}}$ (from linear-power dB calibrated to aircraft-equivalent scale) against cumulative ADS-B outflow $O_t^{	ext{ADS-B}}$ and trailing baseline build rate $\hat{P}_t$:
    $$r_t = \Delta I_t^{	ext{SAR}} - (\hat{P}_t - O_t^{	ext{ADS-B}})$$
  - Flag `RAMP_BOTTLENECK` vs `DELIVERY_HOLD_PILEUP` regimes in `output/a2_conservation_diagnostics.parquet` while keeping primary `a2_adsb_flow_series.parquet` and `a2_sar_stock_series.parquet` 100% orthogonal.
