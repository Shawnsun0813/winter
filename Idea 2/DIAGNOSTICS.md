# DIAGNOSTICS.md — Empirical Coverage & Recall Log (`reit_sno_lab` v2.0)

> Record exact `10-K` property counts, non-REST municipal gaps (e.g., Houston), live permit recall, and optional `P1` hit rates here. **Never drop properties or halt `P0` because of a coverage gap.**

---

## 1. `10-K Item 2` Property Denominator & Geocoding
Run date: 2026-12-31. No property was dropped.

| Ticker | `10-K` Total Properties | Census Geocoded (point used) | Manual Seed Override | Unmatched | Source Filing Date |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `WSR` | 56 | 11 (Census matched 44) | 39 | 6 | 2026-03-06 (`0001437749-26-007232`) |
| `UE` | 73 | 35 (Census matched 41) | 6 | 32 | 2026-02-11 (`0001611547-26-000022`) |

- **Item 2 lists no street addresses.** WSR gives name + metro, UE gives name + state. Addresses came from other SEC filings, county parcel layers and city permit data. The source of each is in `address_source`.
- **No address found in the allowed sources:** 5 WSR (Eldorado Plaza and its land parcel, Heritage, HQ Village, Lake Woodlands Crossing) and 26 UE. Another 1 WSR and 6 UE have an address that Census could not match.
- **Seed coordinates replace the Census point where a better one exists:** 42 parcel centres, 2 from a neighbouring building's permit (Anderson Arbor and its pad), 1 from city permits at the address (South Hulen). Census points sit on the street: median 140 m from the parcel centre, and 11 of 39 are more than 180 m away. Seville was 8,386 m off.
- **South Hulen:** the Census single-address service answered "4801 Overton Hollow" for "4801 Overton Ridge Blvd", about 3 km away. Matches with a different street name are now rejected.
- Some addresses are inferred, not confirmed. Each is noted in `config/property_address_seed.yaml`.

## 2. Municipal Open-Data Portal Schema Verification (`phase0-discover`)
All 7 portals answered with 3 sample rows. Full field lists: `config/municipal_portals_verified.yaml`.

| City | Platform & Dataset ID | Live Status | Banned Planned-Date Column | Actual Final / TCO Column |
| :--- | :--- | :--- | :--- | :--- |
| Austin, TX | Socrata `3syk-w9eu` | LIVE | `expiresdate` | `completed_date` |
| New York, NY | Socrata `rbx6-tga4` + `pkdm-hqz6` | LIVE | `expired_date`; `completion_date` (year `2280` planned!) | Earliest non-renewal `c_of_o_issuance_date` |
| Phoenix, AZ | ArcGIS `Planning_Permit/MapServer/1` | LIVE | `PER_EXPIRE_DATE` | `PER_COMPL_DATE` |
| Scottsdale, AZ | ArcGIS `OpenData_Tabular/MapServer/12` | LIVE | none | none published (status only) |
| Gilbert, AZ | ArcGIS `Growth_Development_Tables_1/MapServer/3` | LIVE | none | `FinalDate` |
| Fort Worth, TX | ArcGIS `CIVIC/Permits/MapServer/0` | LIVE | none | `Status_Date`, only when the status is Final |
| Glenarden, MD (Prince George's) | Socrata `weik-ttee` | LIVE, no coordinates, matched by street | none | none published |
| Dallas, TX | not checked | NOT NEEDED | N/A | N/A (WSR lists no center in the city of Dallas) |
| San Antonio, TX | city CKAN API | `NO_PUBLIC_REST_PORTAL` | N/A | N/A (2 centers retained; an API exists but is not Socrata/ArcGIS) |
| Mesa, AZ | Socrata `jtqq-sfuz` | `NO_PUBLIC_REST_PORTAL` | N/A | N/A (4 centers retained; the dataset returns empty rows) |
| Houston, TX (city) | none | `NO_PUBLIC_REST_PORTAL` | N/A | N/A (6 centers retained in denominator) |

- **Austin:** 39% of commercial permits since 2023 have no coordinates (23,489 of 60,206). These are matched by street address, which added 21 permits. Austin also throttles repeated requests, so all centers are fetched in one request.
- **Phoenix:** the layer holds about 2 years of permits. Older work is invisible.

## 3. `P0` Permit Recall Summary
"Within 180 m" can include a neighbour's permit. "Confirmed on site" also needs the center's own parcel number or street address.

| Ticker | `OPEN_REST_SOCRATA` Count | `OPEN_REST_ARCGIS` Count | `NO_PUBLIC_REST_PORTAL` Count | Centers With `>=1` Retail Permit Hit | Active `SNO` Boxes Matched |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `WSR` | 7 | 20 | 29 (6 in Houston) | 22 of 25 queried; 17 confirmed on site | 0 (WSR discloses no SNO list) |
| `UE` | 7 | 0 | 66 | 7 of 7 queried; 7 confirmed on site | 3 of 15 (all Bruckner Commons) |

| Recall | `WSR` | `UE` |
| :--- | :---: | :---: |
| Confirmed on site / centers queried | 17 / 25 = 68% | 7 / 7 = 100% |
| Confirmed on site / all 10-K centers | 17 / 56 = 30% | 7 / 73 = 10% |
| Within 180 m / centers queried | 22 / 25 = 88% | 7 / 7 = 100% |
| Within 180 m / all 10-K centers | 22 / 56 = 39% | 7 / 73 = 10% |

| Portal | Centers queried | Hit within 180 m | Confirmed on site | Permits matched |
| :--- | :---: | :---: | :---: | :---: |
| Austin | 7 | 7 | 6 | 178 |
| Phoenix | 7 | 4 | 1 | 44 |
| Scottsdale | 9 | 9 | 8 | 131 |
| Gilbert | 1 | 1 | 1 | 12 |
| Fort Worth | 1 | 1 | 1 | 29 |
| New York | 6 | 6 | 6 | 577 (380 by radius only, so not confirmed) |
| Prince George's | 1 | 1 | 1 | 18 |

- **Zero hits in Phoenix:** Arcadia, Anthem Marketplace and Anthem Phase II.
- **Phoenix publishes no parcel number**, so only an exact address can confirm a permit there. The confirmed count is a minimum.
- **Two centers in covered cities were not queried** because they have no coordinates: Heritage (Fort Worth) and Market Street land (Scottsdale).
- **Radius limit:** the largest centers reach past 180 m from their centre point (Market Street about 300 m), so edge permits can be missed where the city publishes no parcel number.
- **12 of 15 UE boxes have no matched permit.** Their stage is read from disclosed project spend, and the row says so.
- **WSR has 20 open permits** in `output/wsr_open_permit_leads.csv` (16 confirmed on site). They are leads, not disclosed SNO leases.
- **WSR is no longer public.** Ares affiliates bought it on 2026-07-14, and it filed to stop SEC reporting on 2026-07-24.
- **Not measured facts:** stage durations, free rent, carry cost and the spend cut-offs are assumptions in `config/sno_finance.yaml`. Box rent is project cost x UE's disclosed 12% average yield.
- **Clock rule:** a band counts from the day the stage was last seen. That is today for city permits, and 2026-09-30 for stages read from spend.
- **UE's supplemental is parsed from HTML**, not PDF, because that is how it is filed.

## 4. `P1` Optional Physical Enrichment Recall (Does Not Gate `P0`)
Run date: 2026-12-31. P1 fills two columns of the audit table. Every P0 cell was re-read afterwards and is unchanged.

| Sensor Module | Eligible Anchor Boxes | Positive Detections | Notes |
| :--- | :---: | :---: | :--- |
| `albedo_check.py` (`>= 25k sq ft` TPO jump) | 2 of 15 (one shared roof) | 2 (one roof) | Former Kmart, Bruckner Commons: dark to white, first white pass 2024-02-09 |
| `weather_hail.py` (`>= 1.75"` SPC hail / rain) | 8 of 15 | 0 hail hits | 29 to 36 heavy-rain or freeze days in the last 365 days. Logged as delay covariate only |
| *Deferred P2*: `FAA 7460-1` cranes / `AFDC` EV | Omitted | Omitted | Excluded by spec (low strip-center relevance) |

**Roof check**
- **Why 13 boxes were not checked:** 8 are new pads with no old roof, 4 have no disclosed size, 1 is under 25,000 sq ft.
- **Bruckner result:** brightness was about 0.09 in autumn 2023 and 0.75 in spring 2024. It has since settled near 0.55. 185 of 303 satellite passes were usable (64 too cold, 54 clouded).
- **When it changed:** between 2023-11-16 (last dark pass) and 2024-02-09. Winter passes in between were skipped because snow and frost also look white.
- **Checked against two nearby roofs** over the same months: they moved by 0.03 and 0.06, against 0.65 here.
- **What it does not prove:** no separate roofing permit was found. The jump fits a new white roof, not an opening date. 2023 permits for the building cover rooftop unit removal and new HVAC.
- **Pixel source:** the official Copernicus files need a login, so the public Earth Search mirror is used. The project owner approved it, and `CONSTITUTION.md` 3.1 now names it.

**Weather and hail**
- **7 boxes have no coordinates** (Bergen, Ledgewood x3, Woodbridge, Montehiedra x2), so their cells stay empty.
- **Zero hail hits is a real zero.** The nearest large report to any UE box is 27.5 km away. The same check finds hits at 6 WSR centers in Texas and Arizona.
- `False` means no large hail was reported within 3 km since 2023-01-01. SPC positions are approximate.
- **NOAA only.** `PLAN.md` also names Open-Meteo, but `CONSTITUTION.md` 3.1 does not allow it.
- **Run order:** `run-p0` rebuilds the table with empty P1 columns, so run `run-p1` and `render` after it.
