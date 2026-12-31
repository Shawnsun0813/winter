# TASKS.md — SDD Execution Checklist (`reit_sno_lab` v2.0)

## Copy-Paste Terminal Launch Prompts (For Cursor Terminal / Claude Code)

### Prompt 1 — Build & Run Complete `P0` (`WSR` & `UE` `10-K` Addresses $\to$ Permits $\to$ Cash Rent Table)
```text
Read CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md in order before writing any code.
Obey CONSTITUTION.md Section 1 (ANTI-DRIFT EXECUTION LOCK): target Small-Cap Retail Strip-Center REITs (WSR, UE) ONLY; NEVER drop non-REST cities like Houston; do NOT run Cox/KM regressions on N<30 boxes; do NOT add `source_pkgs` to pyproject.toml.
Complete Task 0, Task 1, and Task 2 (full P0). Pull WSR's latest 10-K Item 2 property list from SEC EDGAR, geocode all ~55 WSR properties via US Census Batch Geocoder, and run live bbox permit queries against Austin (3syk-w9eu) and Phoenix (plus UE in NYC). Output data/reit_properties.parquet, output/wsr_ue_sno_audit_table.csv, and log actual recall rates in DIAGNOSTICS.md.
```

### Prompt 2 — Optional `P1` Physical Enrichment (`albedo_check` + `weather_hail`) & Final Gate
```text
Continue following CONSTITUTION.md, SPEC.md, PLAN.md, and TASKS.md.
Only after P0 is verified and output/wsr_ue_sno_audit_table.csv exists, complete Task 3 (isolated P1 albedo_check.py and weather_hail.py; skip FAA cranes and AFDC EV chargers) and Task 4 (final 100% engine coverage gate + 300-DPI waterfall plot). Log P1 recall honestly in DIAGNOSTICS.md without altering or halting P0.
```

---

## Sequential Checklist

### Task 0: Environment & Config Skeleton
- [x] Create `pyproject.toml` (Python `>=3.11`, NO `source_pkgs` under `[tool.coverage.run]`).
- [x] Create `.venv` and install `pip install -e ".[dev]"`.
- [x] Create `config/reit_universe.yaml`, `config/municipal_portals.yaml`, `config/architect_taxonomy.yaml`, and `config/sno_finance.yaml`.

### Task 1: Deterministic Core Engines (`100%` Coverage)
- [x] Implement `src/reit_sno/models.py` (`LowMidHighRange`, `PropertyRecord`, `SnoBoxAuditRow`, etc.).
- [x] Implement `src/reit_sno/spatial.py` (`180 m` UTM parcel bbox + radius matching).
- [x] Implement `src/reit_sno/taxonomy.py` (deterministic `L1/L2/L3` Architect rules + optional LLM hook).
- [x] Implement `src/reit_sno/sno_engine.py` (deterministic stage-duration `[LOW, MID, HIGH]` Cash Base Rent quarter + `numpy_financial.irr()` Landlord `TI` `IRR`; zero Cox/KM regression).
- [x] **Gate 1**: `pytest tests/test_spatial.py tests/test_taxonomy.py tests/test_sno_engine.py --cov=reit_sno.spatial --cov=reit_sno.taxonomy --cov=reit_sno.sno_engine --cov-report=term-missing --cov-fail-under=100`

### Task 2: `P0` Live Ingestion & Municipal Permit Pipeline
- [x] Run `phase0-discover` (3 sample rows per city portal) and write verified live schemas to `config/municipal_portals.yaml` (ban planned completion dates).
- [x] Implement `sec_item2_parser.py` (SEC EDGAR `10-K Item 2` + US Census Batch Geocoder) with offline mock test.
- [x] Implement `sno_extractor.py` (`10-Q` Supplemental PDF anchor-box & `SNO` pipeline parser) with offline mock test.
- [x] Implement `permit_tracker.py` (async Socrata/ArcGIS spatial bbox query; NYC 90-day TCO deduplication; tag non-REST cities `NO_PUBLIC_REST_PORTAL`) with offline mock test.
- [x] Execute `run-p0`: produce `data/reit_properties.parquet`, `output/wsr_ue_sno_audit_table.csv`, and `output/wsr_ue_sno_summary.yaml`. Record actual geocoding & permit recall rates in `DIAGNOSTICS.md`.

### Task 3: `P1` Isolated Optional Enrichment (Build ONLY After Task 2 Passes)
- [x] Implement `albedo_check.py` (`Sentinel-2 10m` white-`TPO` roof step-change on anchor boxes `>= 25,000 sq ft`) + offline mock test.
- [x] Implement `weather_hail.py` (`NOAA ASOS/Open-Meteo` rain/freeze days + `NOAA SPC` hail `>= 1.75"`) + offline mock test.
- [x] Execute `run-p1` and log recall statistics in `DIAGNOSTICS.md` (do NOT drop `P0` rows if `P1` finds no TPO roof change).

### Task 4: Rendering & Final Verification Gate
- [x] Render `output/sno_cash_rent_waterfall.png` (300-DPI).
- [x] Run final gate:
  `pytest --cov=reit_sno.spatial --cov=reit_sno.taxonomy --cov=reit_sno.sno_engine --cov-report=term-missing --cov-fail-under=100`
