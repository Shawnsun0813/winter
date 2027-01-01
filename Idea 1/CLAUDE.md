# CLAUDE.md — Operational Brain (`orbital_lab` v2.5)

You are building/upgrading **`orbital_lab` (v2.5)** — a Spec-Driven Development (SDD) Space + Ground Multi-Sensor Physical Fundamentals Engine for heavy industry (`pyrosmelt`, **P0**) and aerospace/auto/Ro-Ro hubs (`aeroport_sar`, **P1**).

## Mandatory SDD Reading Order (Read Before Editing Any File)
1. `CONSTITUTION.md` — Immutable governance & 5-clause `ANTI-DRIFT & ANTI-DOWNGRADE LOCK`.
2. `SPEC.md` — Scope, `P0` vs `P1` build order, non-goals, and empirical *Given / When / Then* acceptance criteria.
3. `PLAN.md` — Directory layout, Pydantic contracts, Kalman state-space math, equity tonnage integration, daily ADS-B + conservation residual, and Zeebrugge AIS/port adapter.
4. `TASKS.md` — Sequential `[ ]` checklist (mark `[x]` ONLY after BOTH coverage AND empirical gates pass; mark `[!] BLOCKED` if an API key or upstream host blocks live verification).
5. `DIAGNOSTICS.md` — Log empirical readings, calibration checks, and genuine external blockers (never hide shortcuts here).

## Non-Negotiable Anti-Downgrade Rules
- **No `source_pkgs` in `pyproject.toml`**: Keep `[tool.coverage.run]` free of `source_pkgs`.
- **Exact Dual Verification Commands**:
  ```bash
  pytest --cov=orbital_core.geometry --cov=pyrosmelt.engine --cov=aeroport_sar.engine --cov=aeroport_sar.conservation --cov-report=term-missing --cov-fail-under=100
  python -m orbital_cli verify-gates
  ```
- **True State-Space Filter (A1)**: Implement 1D Kalman update `(z_mean, z_var)` with sensor variances `R_swir`, `R_viirs`, `R_so2`, process noise `Q`, and `z_low/z_high` derived from posterior `sqrt(z_var)` clipped to `[0, 1]`. No `if/else` overwrite heuristics.
- **Equity Tonnage Integration (A1)**: Populate `nameplate_capacity_tpy` (`K_p`) in `config/a1_global_atlas.yaml` & `config/a1_ground_truth_events.yaml`; integrate `e_{i,p}(t) * (K_p / 365) * z_{p,t}` into `equity_production_tonnes` (`CLF`, `FCX`, `SCCO`) in `output/a1_quarterly_signals.yaml`.
- **Statutory & Macro Anchors (A1)**: Implement `statutory_events.py` (State 24h Excess Emission Reports + WARN Act single-day outage anchors) and `savant_benchmark.py` (Earth-i SAVANT monthly macro cross-calibration).
- **Daily ADS-B + Conservation + Zeebrugge AIS (A2)**: Process **every day** (`>= 2023-11-19`) with targeted geofence/callsign streaming (never 1-in-5 day sparse snapshots that break delivery counts). Keep primary `ADS-B` and `SAR` series strictly unblended, compute `I_t = I_{t-1} + P_t - O_t` diagnostics in `aeroport_sar/conservation.py`, and add `zeebrugge_ais.py` for Ro-Ro berth/AIS draft deltas.
- **Real-Time API Keys**: Check `AIRNOW_API_KEY` and `NASA_FIRMS_MAP_KEY` at startup; if unset, log clearly and mark live-feed tasks `[!] BLOCKED` instead of `[x]`.
