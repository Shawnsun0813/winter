# SPEC.md — Product & Empirical Specification (`reit_sno_lab` v2.0)

## 1. Problem Statement ("The What & Why")
Following retail anchor bankruptcies (`Big Lots`, `Party City`, `Joann`, `Rite Aid`, `Conn's`), Small/Mid-Cap US Strip-Center REITs (`\$600M–\$3B` market cap — below multi-billion-dollar hedge-fund alt-data budgets) promote their **Signed-Not-Open (`SNO`) annualized base rent (`ABR`) pipeline** as locked-in future **Same-Property Cash NOI** growth.

Unlike restaurant chains where future lease addresses are hidden (causing brand-keyword permit blind spots), public Retail REITs legally disclose **100% of their shopping center street addresses and GLA in `SEC Form 10-K Item 2 (Properties)`**. Under **GAAP `ASC 842`** and standard retail leases, **Cash Base Rent** does not start until Landlord White-Box work, tenant build-out (`TI`), **`MEP Final`**, and **`TCO / CO`** complete.

**`reit_sno_lab` (v2.0)** audits each active `SNO` box from **`10-K Item 2` address $\to$ open municipal `Permit / MEP / TCO` milestones $\to$ deterministic `[LOW, MID, HIGH]` Cash Base Rent realization quarter and Landlord `TI` `IRR`**.

## 2. Target Universe
- **Primary Core (`P0`)**:
  - **`WSR` (Whitestone REIT, CIK `0001175535`)**: `~55` open-air retail centers in Texas (`Austin`, `Dallas-Fort Worth`, `Houston`, `San Antonio`) and Arizona (`Phoenix / Scottsdale`).
  - **`UE` (Urban Edge Properties, CIK `0001611547`)**: `~75` retail centers in NYC metro / NJ / MA.
- **Extensible Registry (`config/reit_universe.yaml`)**: `AKR` (Acadia Realty Trust, CIK `0000899629`), `KRG` (Kite Realty Group, CIK `0001286043`).

## 3. Scope Split: `P0` Core Spine vs `P1` Optional Enrichment
| Tier | Modules | Purpose | Blocking Rule |
| :--- | :--- | :--- | :--- |
| **`P0` (Build First)** | `sec_item2_parser.py`, `sno_extractor.py`, `permit_tracker.py`, `spatial.py`, `taxonomy.py`, `sno_engine.py` | Full `10-K` property geocoding, `180 m` bbox municipal permit state machine (`Issued -> MEP Rough -> MEP Final -> TCO/CO`), deterministic `L1/L2/L3` Cash Base Rent audit table (`output/wsr_ue_sno_audit_table.csv`) & `TI` `IRR` | MUST reach 100% completion and pass 100% engine tests before `P1` begins. |
| **`P1` (Optional Enrichment)** | `albedo_check.py`, `weather_hail.py` | (1) `Sentinel-2 L2A (10m)` cool-roof `TPO` albedo step-change (`<= 0.25 -> >= 0.55`) on anchor boxes `>= 25,000 sq ft`; (2) `NOAA ASOS` rain/freeze delay days & `NOAA SPC / MRMS MESH >= 1.75"` hail hits on vacant roofs | Strictly isolated. Low recall or non-TPO roofs are logged in `DIAGNOSTICS.md` and NEVER halt `P0`. |

## 4. Explicit Non-Goals (Forbidden Changes & Deferred `P2`)
- **Deferred / Omitted `P2` Sensors** (do NOT build in v2.0):
  - **`FAA 7460-1` temporary crane notices** (only mandatory `> 200 ft` AGL; 1–2 story strip centers rarely trigger them).
  - **`NREL AFDC` EV charger energizations** (weakly coupled to anchor-box lease commencement).
- **Forbidden Analytical Practices**:
  - Do NOT run Cox proportional hazards or Kaplan-Meier regressions on `N < 30` active `SNO` boxes (overfitting risk).
  - Do NOT pivot to industrial factories, manufacturing plants, data centers, or single-family homebuilding.
  - Do NOT drop `Houston` or non-REST suburban centers from `data/reit_properties.parquet`.
  - Do NOT scrape behind authenticated portals or CAPTCHAs.
  - Do NOT use planned/estimated municipal completion dates or un-deduplicated 90-day NYC TCO renewals.

## 5. Verifiable Acceptance Criteria (*Given / When / Then*)

1. **Full `10-K Item 2` Denominator Preserved**:
   - *Given* `WSR` (`~55` centers) and `UE` (`~75` centers) SEC `10-K Item 2` filings,
   - *When* `sec_item2_parser.py` runs with US Census Batch Geocoder,
   - *Then* `data/reit_properties.parquet` retains 100% of centers with `lat`, `lon`, `city`, `county`, `apn_or_bbl` (where public), and explicit `permit_api_status` (`OPEN_REST_SOCRATA`, `OPEN_REST_ARCGIS`, or `NO_PUBLIC_REST_PORTAL`).
2. **Live Open-Data Permit Recall Verified**:
   - *Given* geocoded `WSR` properties in `Austin` (`3syk-w9eu`) and `Phoenix` (plus `UE` in `NYC`),
   - *When* `permit_tracker.py` executes `180 m` UTM spatial-bbox queries using verified live schemas,
   - *Then* multi-suite permits resolve to the parent shopping center, records are classified into `L1 / L2 / L3`, and actual recall counts & non-REST counts are recorded in `DIAGNOSTICS.md`.
3. **Zero Overfitting & Deterministic Cash Rent Table**:
   - *Given* extracted `SNO` anchor boxes and municipal permit stages,
   - *When* `sno_engine.py` executes,
   - *Then* `output/wsr_ue_sno_audit_table.csv` outputs each box's current stage, days elapsed, `[LOW, MID, HIGH]` expected `TCO` date and Cash Base Rent realization quarter (distinct from GAAP Straight-Line Rent), Landlord `TI` `IRR` via `numpy_financial.irr()`, timestamps, and `source_attribution`.
4. **P1 Isolation Verified**:
   - *Given* `P0` passes and writes `output/wsr_ue_sno_audit_table.csv`,
   - *When* `P1` (`albedo_check.py`, `weather_hail.py`) runs,
   - *Then* any anchor box without a white `TPO` roof jump or hail hit leaves `P0` rows intact and records coverage statistics in `DIAGNOSTICS.md`.
5. **100% Engine Unit-Test Coverage**:
   - *Given* offline unit & mock tests,
   - *When* `pytest --cov=reit_sno.spatial --cov=reit_sno.taxonomy --cov=reit_sno.sno_engine --cov-report=term-missing --cov-fail-under=100` runs,
   - *Then* coverage equals `100%` with zero failures.
