# DIAGNOSTICS.md — Funnel Telemetry & Schema Log (`dataselection_v2` / `dataselection.cloud` v2.0)

> Live schemas, height tiers, funnel counts and fallbacks. **Never halt `P0` over an optional fallback.**
> Text between `AUTO` markers is rewritten by `python -m dataselection.cli`; edit anything else by hand.

---

## 1. License Hygiene Verification
| Check | Status | Notes |
| :--- | :--- | :--- |
| Zero `Overture Maps` (`ODbL 1.0`) references in `src/` / `tests/` / `config/` | PASS (2026-12-31) | Enforced by `tests/test_adapters_mock.py::test_forbidden_footprint_source_is_absent` |
| Building footprints from `FEMA / ORNL USA Structures` (`CC BY 4.0`) | PASS (2026-12-31) | `USA_Structures_View` FeatureServer layer 0 |

## 2. Live Utility `Load ICA` Inspection

### `PG&E GRIP` (P0 slice)
<!-- AUTO:schema_pge_grip -->
- **Endpoint**: `https://services2.arcgis.com/mJaJSax0KPHoCNB6/arcgis/rest/services/DRPComplianceRelProd/FeatureServer/3` (layer `LineDetail`, max record count 2000)
- **Verified load field**: `LoadCapacity_kW` (esriFieldTypeInteger)
- **Generation/PV fields present but never requested**: `GenCapacity_kW`, `GenericPVCapacity_kW`, `GenCapacity_no_OpFlex_kW`, `GenericCapacity_no_OpFlex_kW`, `limiting_criteria_pvof`, `limiting_month_hour_pvof`, `limiting_criteria_pvnoof`, `limiting_month_hour_pvnoof`
- **All live fields**: `FeederId`, `FeederName`, `CSV_LineSection`, `LoadCapacity_kW`, `voltage_kv`, `phase_cnt`, `limiting_month_hour`, `limiting_criteria`, `ICA_Analysis_Date`, `GenCapacity_kW`, `GenericPVCapacity_kW`, `GenCapacity_no_OpFlex_kW`, `GenericCapacity_no_OpFlex_kW`, `limiting_criteria_of`, `limiting_month_hour_of`, `limiting_criteria_noof`, `limiting_month_hour_noof`, `limiting_criteria_pvof`, `limiting_month_hour_pvof`, `limiting_criteria_pvnoof`, `limiting_month_hour_pvnoof`, `ScreenL`, `Publish`, `OBJECTID`, `globalid`, `lica_analysis_date`, `Division`, `Last_Update_On_Map`, `Shape__Length`
<!-- /AUTO:schema_pge_grip -->

### `SCE DRPEP` (configured, not run)
<!-- AUTO:schema_sce_drpep -->
- **Endpoint**: `https://drpep.sce.com/arcgis_server/rest/services/Hosted/ICA_Layer/FeatureServer/0` (layer `ICA - Circuit Segments`, max record count 2000)
- **Verified load field**: `ica_overall_load` (esriFieldTypeString)
- **Generation/PV fields present but never requested**: `uniform_generation`, `uniform_generation_op_flex`, `ica_overall_pv`, `ica_overall_pv_op_flex`, `most_limiting_criteria_pv_sg`, `most_limiting_criteria_pv_of`
- **All live fields**: `system_name`, `substation_name`, `substation_voltage`, `circuit_name`, `circuit_voltage`, `section_id`, `node_id`, `uniform_generation`, `uniform_generation_op_flex`, `ica_overall_pv`, `ica_overall_pv_op_flex`, `ica_overall_load`, `disclaimer`, `note`, `lgp_flag`, `most_limiting_criteria_ug_sg`, `most_limiting_criteria_ug_of`, `most_limiting_criteria_lsg`, `most_limiting_criteria_pv_sg`, `most_limiting_criteria_pv_of`, `phase`, `download_link`, `download_link_microgrid`, `download_link_forecast`, `download_link_microgrid_forecas`, `changed_date`, `changed_date_forecast`, `objectid`, `trigger_date`, `SHAPE__Length`
<!-- /AUTO:schema_sce_drpep -->

### `ConEd` (configured, not run)
<!-- AUTO:schema_coned -->
- **Endpoint**: `https://services.arcgis.com/ciPnsNFi1JLWVjva/arcgis/rest/services/CECONY_EVM_Feeders_Prod/FeatureServer/0` (layer `Summer Load Capacity for 3PH Feeders`, max record count 2000)
- **Verified load field**: `EV_HEADROOM` (esriFieldTypeDouble)
- **Generation/PV fields present but never requested**: none
- **All live fields**: `OBJECTID`, `SUBSTATION`, `FEEDER_ID`, `TOTAL_XFMR_CAPACITY`, `VOLTAGE_KV`, `SUBST_PEAK`, `EV_HEADROOM`, `ELEC_HEADROOM`, `UPDATED_DATE`, `NOTES`, `Shape__Length`
<!-- /AUTO:schema_coned -->

## 3. `PG&E GRIP` Vertical Slice Funnel Counts
<!-- AUTO:funnel -->
Run generated 2026-12-31T15:23:41Z, region: Silicon Valley spillover / East Bay.

| Funnel layer (in run order) | Count | Notes |
| :--- | ---: | :--- |
| Layer 1a: line sections `Load ICA >= 3.0 MW` | 23,135 | 296 feeders, 3-phase only |
| Layer 1b: still `>= 3.0 MW` after feeder and substation-bank limits | 20,494 | 236 feeders; wire capacity alone overstates what the bank can serve |
| Layer 2: within `35 km` of a core IXP | 19,794 | 235 feeders; 12 core facilities from cached `/api/fac` |
| Layer 3a-i: `USA Structures` `40,000-120,000 sq ft` | 3,864 | All uses, inside the feeder envelope |
| Layer 3a-ii: warehouse / industrial occupancy | 1,519 | Drops offices, retail, schools, labs, unclassified |
| Layer 3a-iii: within `300 m` of a qualifying feeder | 860 | Nearest qualifying section, not the best one |
| Layer 3c: outside `FEMA NFHL` 100-year flood zones | 686 | Run before LiDAR; 0 dropped because no flood zone could be verified |
| Layer 5: `BAAQMD 305 m` school / hospital / PM2.5 flagged | 53 | Kept in the ranking with +12-18 months and Tier-4 CapEx |
| Shortlist sent to 3DEP LiDAR | 250 | Best 250 of 686 by base-case NPV |
| Layer 3b: `3DEP nDSM p95 >= 9.5 m` | 70 | 26 of these also have a MEDIAN roof height at or above it |
| Ranked Top 5 | 5 | By base-case NPV; at most one site per feeder and per substation bank |
<!-- /AUTO:funnel -->

## 4. `USGS 3DEP` Height Source Tier Breakdown
<!-- AUTO:height -->
Run generated 2026-12-31T15:23:41Z, region: Silicon Valley spillover / East Bay.

| Tier | Buildings | Share | Notes |
| :--- | ---: | ---: | :--- |
| `PC_3DEP_HAG_COG` | 19 | 0.076 | Primary: Planetary Computer `3dep-lidar-dsm` minus `3dep-seamless`, HTTP range |
| `AWS_3DEP_EPT` | 214 | 0.856 | Secondary: `s3://usgs-lidar-public` octree nodes, decoded with `laspy` |
| `USA_STRUCTURES_HEIGHT_FALLBACK` | 6 | 0.024 | Tertiary: `HEIGHT` attribute, already in metres |
| `NO_HEIGHT_FROM_ANY_TIER` | 11 | 0.044 | Dropped; height could not be established |
<!-- /AUTO:height -->

**Why the primary tier uses `3dep-lidar-dsm` minus `3dep-seamless`, not `3dep-lidar-hag`** (both are allowed by PLAN 4.3)
- The HAG layer is built with a ground filter (PDAL SMRF) that labels wide flat roofs as ground. Warehouse roofs then read close to 0 m.
- Checked on 18 East Bay buildings against the AWS point clouds (2026-12-31):

| Primary tier source | Typical gap, 95th percentile | Typical gap, median roof |
| :--- | ---: | ---: |
| `3dep-lidar-hag` | -0.73 m | **-7.16 m** |
| `3dep-lidar-dsm` minus `3dep-seamless` | -0.45 m | -0.31 m |

- Three of the 18 fall on opposite sides of 9.5 m in the two tiers, each within about 1 m of the limit. Treat any building within 1 m of 9.5 m as "measure on site".
- `HEIGHT` in `USA Structures` is already in metres, so PLAN's feet-to-metres step is not applied.
- Six shortlisted "industrial" footprints read 25-94 m tall, so they are towers, not warehouses. None is in the Top 5.

## 5. Ashburn VA Integration Test (`Dominion GS-5 >= 25 MW`)
| Scenario | Status | `IRR [LOW / MID / HIGH]` | `NPV USD [LOW / MID / HIGH]` |
| :--- | :--- | :--- | :--- |
| `tests/test_integration_ashburn_va.py` (`39.0437, -77.4875`) | PASS (2026-12-31) | 0.016 / 0.138 / 0.235 | -221.0M / 107.7M / 450.0M |

## 6. Known Limits & Fallbacks
| Item | Status | Effect |
| :--- | :--- | :--- |
| `Industrial/Light` class in `USA Structures` | Admits offices and R&D buildings | 2 of the Top 5 (ranks 1 and 4) do not look like warehouses from the air. Notes: `config/site_reviews.yaml` |
| Substation bank missing for `SAN LEANDRO U 1115` (rank 2) | No bank record published | Sites on the same substation are assumed to share it, so only one can rank |
| `config/tariffs_sce_tou8.yaml` | Stale 2022 rates, `STALE_SECONDARY_SOURCE` | Must be replaced before any SCE run. Not used in this slice |
| `config/tariffs_coned_sc9.yaml` | Delivery rates verified; supply 0.095 USD/kWh assumed | Not used in this slice |
| `config/tariffs_dominion_gs5.yaml` | Only Fuel Rider A included | Ashburn bill is understated. Not used in this slice |
| EPA 2025 file | No Bay Area PM2.5 or NO2 yet | 2024 values used |

## 7. Zoning Check (`P1`, flags only)
Run 2026-12-31. District from each city's official GIS map; rules in `config/zoning.yaml`. It does not change the funnel, the ranking or any number.

| Rank | Site | District | Data centers | Rule source |
| ---: | :--- | :--- | :--- | :--- |
| 1 | Milpitas | BPRD | Permitted, no use permit | City code, Table B.10.020-A (PDF page 76) |
| 2 | San Leandro | IG | Conditional Use Permit (reported) | Secondary: public meeting records |
| 3 | Fremont | C-R | **Not allowed** | Secondary: copy of the city code, local news |
| 4 | Sunnyvale | MP-E2 | Needs an "MPP" permit | Secondary: search extract of the city code |
| 5 | San Jose | IP | Special Use Permit | Secondary: law-firm summary, local news |

- **AI reader not yet proven live.** The one live call (Milpitas, 30 pages) was rejected because the API account has no credit. It fell back to a keyword scan as designed. The reader is covered by offline tests only.
- **Keyword scans mislead.** Generator noise limits on PDF pages 331-333 apply to telecom sites only. The Milpitas rule was read by hand (Claude, in session).
- **City sites that refused automated reading (HTTP 403):** fremont.gov, codepublishing.com, ecode360.com, sjeconomy.com, the Legistar API and sanjose.legistar.com. Save those PDFs by hand and run `python -m dataselection.cli read-zoning --city "San Jose" --district IP --pdf <file>`.
- **Changing law:** Fremont's data center ordinance is tentatively set for adoption on 2027-01-05. San Jose adopted standards on 2026-12-08. A Sunnyvale commission is due to discuss a moratorium recommendation in January 2027.
