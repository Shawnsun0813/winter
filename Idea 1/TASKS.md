# TASKS.md — SDD Execution Checklist (`orbital_lab` v2.5)

> **HONEST CHECKBOX RULE**: Mark `[x]` ONLY after BOTH unit tests AND live empirical verification pass. If an external API key is unset or an upstream host returns HTTP 403, mark `[!] BLOCKED (<reason>)` — NEVER downgrade to a stub/constant and mark `[x]`.

## Copy-Paste Terminal Launch Prompts

### Prompt 1 — Upgrade `P0` (`pyrosmelt` v2.5: Kalman Filter + Equity Tonnage + Statutory/SAVANT)
```text
Read CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md in order before writing any code.
Obey the ANTI-DOWNGRADE LOCK in CONSTITUTION.md:
1. Replace the if/else step_state() in src/pyrosmelt/engine.py with a true 1D variance-propagating Kalman filter (z_mean, z_var, kalman_gain).
2. Populate nameplate_capacity_tpy (K_p) in config/a1_global_atlas.yaml and config/a1_ground_truth_events.yaml, and output quarterly equity_production_tonnes [LOW, MID, HIGH] for CLF, FCX, SCCO in output/a1_quarterly_signals.yaml.
3. Implement statutory_events.py (State Excess Emission + WARN Act) and savant_benchmark.py (Earth-i SAVANT monthly cross-check).
Complete Tasks 0-2 and pass both 100% engine coverage and `python -m orbital_cli verify-gates --scope a1`.
```

### Prompt 2 — Upgrade `P1` (`aeroport_sar` v2.5: Daily ADS-B + Conservation Residual + Zeebrugge AIS)
```text
Continue following CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md.
Complete Tasks 3-4:
1. Upgrade adsb_lol.py from 1-in-5 day sparse snapshots to full-daily geofenced extraction (>= 2023-11-19) so 2025 WA delivery counts pass empirical bounds.
2. Implement aeroport_sar/conservation.py (I_t = I_{t-1} + P_t - O_t residual diagnostics) strictly separate from primary ADS-B and SAR outputs.
3. Implement zeebrugge_ais.py for Ro-Ro port-call/AIS outflow.
Pass 100% coverage across all four engine modules AND `python -m orbital_cli verify-gates`.
```

---

## Sequential Checklist

### Task 0: Config & Contract Upgrade
- [x] Add `kalman` noise parameters (`Q`, `R_swir`, `R_viirs`, `R_so2`, `R_statutory`) to `config/engine_params.yaml`.
- [x] Populate `nameplate_capacity_tpy` (`K_p`) and `issuer_ticker` across all `40–50` non-China plants in `config/a1_global_atlas.yaml` and `config/a1_ground_truth_events.yaml` (using Gijón `43.52463, -5.73583`).
- [x] Create `config/a1_statutory_events.yaml` (Excess Emission / WARN Act anchors) and `config/a1_savant_reference.yaml` (Earth-i SAVANT monthly macro series).

### Task 1: `pyrosmelt` Kalman State-Space & Equity Tonnage Engine (**P0**)
- [x] Upgrade `src/pyrosmelt/engine.py` to genuine 1D Kalman state-space filter (`z_var`, `kalman_gain`, uncertainty from `sqrt(z_var)`); remove static `if/else` box overwrite.
- [x] Add detection rates per process class (`p_det`, `p_false`) with unequal weight for hot and cold passes: calibrated on 2021-2022 only, frozen, then compared once with the 2023-2025 company reports.
  - The comparison is done, its result is weak: average miss 0.114, or 0.068 with night fires, against 0.084 for "always at full capacity"; yearly direction 2 of 4 (`DIAGNOSTICS.md` 6.4).
- [x] Count a long silence of night fires as weak evidence of a stop (`PLAN.md` section 4): limit per plant from 2021-2022 known-running days only, Miami 15 nights, no other plant qualifies.
  - Works as specified, but hardly moves anything: 13 nights in four years, Miami 2025Q1 0.857 to 0.854 (`DIAGNOSTICS.md` 6.2).
- [x] Implement daily equity-tonnage integration `e_{i,p}(t) * (K_p / 365.25) * z_{p,t}` and issuer-quarter rollup (`CLF`, `FCX`, `SCCO`).
- [x] Implement `statutory_events.py` and `savant_benchmark.py` with offline mock tests.
  - [!] BLOCKED (HTTP 403): Arizona DEQ excess-emission reports for Miami and Hayden. No excess-emission report that officially states a stopped furnace was found elsewhere, so the only anchor in use is the Dearborn WARN notice (`DIAGNOSTICS.md` 6.5).
- [x] **Gate 1**: `pytest tests/test_geometry.py tests/test_pyrosmelt_engine.py tests/test_pyrosmelt_adapters_mock.py --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov-report=term-missing --cov-fail-under=100`

### Task 2: `P0` Live Execution & Live-Key Audit
- [x] Run `benchmark-a1` and `atlas-scan` $	o$ `output/a1_observability_matrix.csv` (50/50 rows), `output/a1_quarterly_signals.yaml` (with `equity_production_tonnes`), `output/a1_savant_crosscheck.csv`, `output/a1_ground_truth_curves.png`.
- [x] Verify live keys (`AIRNOW_API_KEY`, `NASA_FIRMS_MAP_KEY`): mark `[x]` only if live data fetched, otherwise mark `[!] BLOCKED` explicitly.
  - Both fetched live on 2026-12-31 (`diagnostics/a1_live_feeds.csv`). NASA night fires enter the Miami estimate. AirNow delivers at four plants, but not at Burns Harbor, so no estimate uses it yet.
- [x] Compare with the 2026Q1 to 2026Q3 company reports, as far as they publish anything (`check-reports`, `diagnostics/a1_report_check_quarterly.csv`).
  - Result is thin: FCX gives no quarterly smelter tonnes, SCCO only Ilo and La Caridad together. Ilo alone for 2026Q1 is 0.038 too high, the same as "always at full capacity" (`DIAGNOSTICS.md` 6.8).
- [x] Freeze the 2026Q4 estimate as a live forecast before the companies report (`output/live_forecast/2026Q4/`, 2027-01-01 13:45 UTC). Never edit or write it again.
- [ ] Score the 2026Q4 forecast after FCX and SCCO have reported (expected late January 2027, Miami by level only with the 10-K).

### Task 3: `aeroport_sar` Daily ADS-B, Conservation Residual & Zeebrugge AIS (**P1**)
- [ ] Upgrade `adsb_lol.py` to full-daily geofenced extraction (`>= 2023-11-19`, zero 1-in-5 day skipping) with compact daily Parquet cache.
- [ ] Implement `src/aeroport_sar/conservation.py` (`r_t = ΔI_t - (P_hat_t - O_t)`) keeping primary `ADS-B` and `SAR` series strictly unblended.
- [ ] Implement `src/aeroport_sar/adapters/zeebrugge_ais.py` + offline mock test.
- [ ] Execute `run-a2` $	o$ `output/a2_adsb_flow_series.parquet`, `output/a2_sar_stock_series.parquet`, `output/a2_zeebrugge_ais_series.parquet`, `output/a2_conservation_diagnostics.parquet`, `output/a2_dual_series_tearsheet.png`.

### Task 4: Final Dual-Gate Sign-Off
- [ ] Implement `src/orbital_cli/verify_gates.py` asserting: (a) 50/50 atlas rows, (b) non-null `z_var` & `equity_production_tonnes` for `CLF`/`FCX`/`SCCO`, (c) `a2_conservation_diagnostics.parquet` populated & unblended primary series, (d) 2025 WA ADS-B deliveries `>= 40`.
  - Written, and the A1 half passes 13 of 13 (`--scope a1`). Stays unticked: 4 of 5 A2 checks fail until Task 3 is built.
- [ ] Pass `pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov=aeroport_sar.conservation --cov-report=term-missing --cov-fail-under=100` AND `python -m orbital_cli verify-gates`.

### Task 5: Fundamental Nowcasting & Directional Validation Gate
- [ ] Generate `output/a1_nowcasting_validation.csv` comparing quarterly equity-production YoY (`DAR_q`) against historical reported quarterly production for `CLF`, `FCX`, and `SCCO`.
- [ ] Log pre-outage baseline stability (parallel-trends check) for statutory outage benchmarks and Zeebrugge SAR-vs-AIS congestion vs throughput regime classification in `DIAGNOSTICS.md`.
