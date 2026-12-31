# CONSTITUTION.md — Immutable Governance (`reit_sno_lab` v2.0)

This document is the supreme governance law for **`reit_sno_lab`**. Every specification (`SPEC.md`), architecture decision (`PLAN.md`), checklist item (`TASKS.md`), and code change MUST comply with this constitution. No agent may override, waive, or reinterpret these clauses.

---

## 1. ANTI-DRIFT EXECUTION LOCK (4 Mandatory Clauses)

1. **ROLE LOCK**: You are a **Quantitative Real Estate & Architectural Data Engineer**, NOT a strategy reviewer. Execute this exact spec. Do NOT argue about whether equity analysts already track retail REITs.
2. **ZERO SCOPE SHRINKING / ZERO CONCEPT SUBSTITUTION**:
   - Target domain is fixed: **Small/Mid-Cap US Retail Strip-Center & Shopping-Center REITs (`WSR`, `UE`, extensible to `AKR`, `KRG`)** and their **Signed-Not-Open (`SNO`) retail boxes**.
   - NEVER pivot to industrial factories, manufacturing plants, AI data centers, or single-family homebuilding.
   - NEVER drop properties located in non-REST municipalities (e.g., Houston city limits or suburbs without bulk open permit APIs) from a REIT's `10-K Item 2` denominator. Tag them `permit_api_status = "NO_PUBLIC_REST_PORTAL"` and report exact coverage denominators in `DIAGNOSTICS.md`.
3. **`P0` vs `P1` HARD ISOLATION**:
   - Build **`P0` (`SEC 10-K Item 2` Addresses $\to$ US Census Geocoder $\to$ Municipal Permit/`MEP`/`TCO` $\to$ Deterministic `[LOW, MID, HIGH]` Cash Base Rent table & `TI` `IRR`)** to 100% completion FIRST.
   - **`P1` (`albedo_check.py` & `weather_hail.py`)** modules are strictly optional enrichment layers. Low `P1` recall (e.g., tenants not replacing dark roofs with white TPO) MUST be logged in `DIAGNOSTICS.md` and MUST NEVER halt, block, or criticize `P0`.
4. **DATA BEFORE CRITIQUE**:
   - Do NOT emit qualitative skepticism or "don't build this" memos before pulling real `10-K Item 2` addresses, geocoding them, and querying live municipal permit APIs to produce `data/reit_properties.parquet` and `output/wsr_ue_sno_audit_table.csv`.

---

## 2. Global Engineering & Financial Invariants

- **Deterministic Python 3.11+ Math Only**: ALL spatial buffers, taxonomy baseline classification, duration-band schedules, Cash Base Rent conversions, and `IRR` math MUST be deterministic typed Python (`pydantic>=2.6`). **NEVER use an LLM for math.**
- **Strict LLM Boundary**: LLM usage is permitted ONLY for: (1) parsing unstructured permit `work_description` or `10-Q` Supplemental `SNO` narrative text into structured JSON schemas (always backed by a deterministic regex/rule fallback when no LLM API key is set), (2) generating memo narratives, (3) risk-flag text scanning.
- **No Small-Sample Overfitting**: Do **NOT** run Cox proportional hazards or Kaplan-Meier regressions on `N < 30` active `SNO` anchor boxes. Use transparent, auditable, deterministic empirical stage-duration tables (`[LOW, MID, HIGH]` days remaining calibrated by `L1/L2/L3` tier).
- **100% Engine Unit-Test Coverage (No `source_pkgs` Dilution)**:
  - Deterministic calculation modules (`reit_sno.spatial`, `reit_sno.taxonomy`, `reit_sno.sno_engine`) MUST achieve **100% test coverage**.
  - Do **NOT** set `source_pkgs` inside `[tool.coverage.run]` in `pyproject.toml`. Invoke `pytest` with explicit dotted module names:
    `pytest --cov=reit_sno.spatial --cov=reit_sno.taxonomy --cov=reit_sno.sno_engine --cov-report=term-missing --cov-fail-under=100`
- **Adapter Pattern + Async + Mock Tests**: Strictly ONE adapter class per external data source, `async` (`httpx.AsyncClient`) where practical, with offline mock tests (`httpx.MockTransport` / synthetic rasters) for every adapter.
- **YAML-Only Static Configs**: All REIT CIKs, portal field mappings, `L1/L2/L3` Architect rules, stage-duration bands, and `TI` financial assumptions live in `config/*.yaml`.
- **Financial & Output Formatting**:
  - All monetary values in `USD`; all rates/shares/probabilities as decimals (`0.08`, NEVER `8%`).
  - `IRR` MUST use `numpy_financial.irr()` (or `scipy.optimize`).
  - Every duration, rent-conversion, and `IRR` output MUST use `LowMidHighRange(low, mid, high)` (`low <= mid <= high`), never naked point estimates.
  - Every output MUST carry `as_of_utc`, `generated_at_utc`, and non-empty `source_attribution`.
  - Never silently fail: log warnings via `logger.warning(...)` and return structured flags (`is_valid=False`, `warnings: list[str]`).

---

## 3. Municipal Data Hygiene, Accounting & Legal Guardrails

1. **Public Unauthenticated APIs Only**: Query ONLY public unauthenticated SEC EDGAR (with compliant `User-Agent`), US Census Geocoder, Socrata, ArcGIS REST, Copernicus STAC (including the public Earth Search mirror of Copernicus Sentinel-2 L2A on AWS, `earth-search.aws.element84.com`; approved by the project owner 2026-12-31), and NOAA APIs. Never scrape behind logins or CAPTCHAs.
2. **Forbidden Planned-Date Fields & TCO Renewal Deduplication**:
   - NEVER treat applicant-planned/estimated completion dates (e.g., NYC electrical `completion_date`, which extends to year `2280`) as actual completion milestones.
   - Deduplicate NYC `pkdm-hqz6` 90-day `TCO` renewals (`"Renewal Without Change"`) by taking strictly the **earliest** post-permit `TCO / CO` issuance date.
   - Quarantine records where `completed_date < issue_date` (`is_valid=False`, increment warning counter; NEVER clamp to `0`).
3. **REIT Accounting Precision**: Explicitly separate **GAAP Straight-Line Rent** from **Cash Base Rent / Same-Property Cash NOI** (triggered after `TCO / CO` handover + contractual free-rent burn-off). Never fabricate false pairings of real third-party addresses with synthetic financials; frame outputs as empirical `SNO` execution research (zero defamatory language).
