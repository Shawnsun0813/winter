# Investment Committee Memo: 7.2 MW Edge AI conversion, Fremont, Alameda County

**Site** USAS-51397194 at 37.51123, -121.94974 | **Data as of** 2026-12-31T00:00:00Z | **Generated** 2026-12-31T15:23:13Z

> Pre-application screening memo. It does not replace a utility System Impact Study, an appraisal, or legal, tax and engineering advice.

## Recommendation: DO NOT ADVANCE: ZONING CONFLICT

The site is in Fremont district C-R, where data centers are not allowed. Regional Commercial district for large retail, hotels and auto sales. Data centers are not listed and data processing services are not allowed. A new data center ordinance passed first reading 6-1 on 2026-12-08, with adoption tentatively set for 2027-01-05; it needs a conditional use permit and limits sites to selected districts. The base case NPV of USD 40.6M assumes the project can be permitted, so it does not apply unless the city confirms otherwise in writing.

| Return (pre-tax, unlevered) | Low | Mid | High |
| :--- | ---: | ---: | ---: |
| Project IRR (decimal) | 0.023 | 0.154 | 0.257 |
| Project NPV | -USD 51.9M | USD 40.6M | USD 141.3M |
| Total CapEx, including purchase | USD 82.6M | USD 96.0M | USD 104.2M |
| NPV gained vs. waiting 36 months for a substation | -USD 2.1M | USD 12.9M | USD 27.5M |
| Billable IT power (MW) | 5.34 | 6.08 | 6.12 |
| Months to energization | 10 | 11 | 12 |

Low, mid and high returns come from three full scenarios. Low stacks every unfavourable input at once; high stacks every favourable one. CapEx and months are listed in numeric order, so the lowest CapEx belongs to the highest-return scenario.

## Why not the higher-ranked sites

- **Rank 1, Milpitas, Santa Clara County** (mid NPV USD 80.7M): aerial photos do not confirm it is a warehouse.
- **Rank 2, San Leandro, Alameda County** (mid NPV USD 43.2M): no substation-bank record, so capacity rests on wire and feeder values only.

## Why this building

| Test | Result | Threshold |
| :--- | :--- | :--- |
| Load capacity | 7.18 MW on feeder NEWARK 21KV 2108, 79 m away | >= 3.0 MW, <= 300 m |
| Fiber | 2.9 km to Hurricane Electric Fremont 1 (3 exchanges, 40 networks) | <= 35 km |
| Footprint | 40,101 sq ft, Industrial/Light | 40,000-120,000 sq ft |
| Roof height (exterior) | 10.8 m at the 95th percentile, 10.3 m median | >= 9.5 m (95th percentile) |
| Roof flatness | 0.97 m standard deviation from a flat plane | Information only |
| Flood | FEMA zone X | Not A / AE / V / VE |
| Seismic | PGA 0.90 g, adds USD 601,513-USD 1.0M | Adder applies at >= 0.40 g |

Height source: AWS_3DEP_EPT (CA_AlamedaCo_2_2021, +/- 0.3 m). Interior clear height is lower than exterior roof height, typically by 1 m or more, and must be measured on site.

Aerial check (2026-12-31): Looks like a warehouse with a lower front section, truck docks on the east side and a large vehicle yard. Vehicles suggest it is occupied. Power-line towers stand close to its west side, so check for easements. Source: USGS NAIP Plus aerial imagery (public domain), visual read by Claude, to be confirmed by a person.

## Zoning

| Question | Answer |
| :--- | :--- |
| District (city zoning map) | Fremont C-R |
| Data center use | **not allowed** |
| Permit | None available in this district |
| How sure | from a secondary source, not yet confirmed in the city's code, checked 2026-12-31 |

Regional Commercial district for large retail, hotels and auto sales. Data centers are not listed and data processing services are not allowed. A new data center ordinance passed first reading 6-1 on 2026-12-08, with adoption tentatively set for 2027-01-05; it needs a conditional use permit and limits sites to selected districts.

Source: Third-party copy of Fremont Municipal Code Table 18.45.060-1 (https://gocodebook.com/library/us/ca/fremont-zoning/chapter-18.45-commercial-districts); Tri-City Voice and Patch, December 2026.

## Power

The 7.18 MW figure is the tightest of three published load limits; the **line section** binds.

| Line section | Feeder | Substation bank |
| ---: | ---: | ---: |
| 7.18 MW | 8.92 MW | 8.35 MW |

- Utility analysis date: Jul 2026. Limiting factor on the line: Thermal.
- Hosting capacity is a snapshot, not a reservation. Another customer can take it before an application is filed.
- Putting all of it in this building means 179 W per sq ft of footprint. Liquid cooling, equipment yard space and floor loading all need checking.

## Cooling and billable power

Weather: 77,991 valid hours at NUQ (NOAA/FAA ASOS hourly METAR via Iowa Environmental Mesonet). Heat-island allowance: 1.0-4.0 C (planning prior, not measured at this site).

| | Low | Mid | High |
| :--- | ---: | ---: | ---: |
| Annual average PUE | 1.174 | 1.181 | 1.188 |
| Peak PUE (99.6th percentile hour) | 1.279 | 1.331 | 1.346 |
| IT power, annual average (MW) | 6.05 | 6.08 | 6.12 |
| IT power, hottest hours (MW) | 5.34 | 5.40 | 5.61 |

The low case leases only the hottest-hour power. Mid and high assume the battery carries the extra cooling load in those hours.

## Backup diesel air permit (BAAQMD Reg 2 Rule 5)

**Not triggered**: no K-12 school or hospital within 305 m of the building edge, so no delay or Tier-4 cost is added. Day-care centres and homes are not in this screen and can still matter to the air district.

Background air: PM2.5 8.0 ug/m3 (San Jose - Jackson, 2024, 18.7 km away); NO2 11.7 ppb (San Jose - Jackson, 2024, 18.7 km away, incomplete year).

## Tariff and battery

- Tariff: PGE_B20_PRIMARY, rates effective 2026-03-01. Year-1 bill: USD 5.1M-USD 9.5M.
- The model assumes tenants reimburse 0.90-1.00 of that bill.
- Battery: 1.4 MW / 5.7 MWh. Year-1 savings: USD 285,849-USD 287,117.
- Sec. 48E credit at 0.30: USD 603,036-USD 947,628. It applies to the battery only, a small part of total CapEx. Energy-community status is not claimed.

## What moves the answer (base case)

| Change | IRR | NPV |
| :--- | ---: | ---: |
| Base case | 0.154 | USD 40.6M |
| No terminal value (10-year cash flows only) | 0.032 | -USD 27.0M |
| Rent 15% lower | 0.121 | USD 14.5M |
| Conversion CapEx 15% higher | 0.134 | USD 27.4M |
| Only 80% of the power bill recovered from tenants | 0.129 | USD 20.3M |
| Utility confirms 25% less capacity | 0.145 | USD 26.3M |

## Open items before a letter of intent

1. File a load application with the utility and get written capacity. This is the largest single risk.
2. Survey clear height, slab, roof structure and column grid.
3. Confirm ownership, tenancy and asking price. None of these are in this screen. Get a written zoning confirmation from the city.
4. Get fiber route quotes; distance to an exchange is not a lit path.
5. Meet the air district on generator count, run hours and nearby homes.

**Flags raised by the engine**

- FOOTPRINT_NEAR_LIMIT: 40,101 sq ft is within 0.05 (decimal share) of the 40,000 sq ft limit, which is inside the mapping error; survey the real floor area.
- FLOOD_NOTE: footprint touches '0.2 PCT ANNUAL CHANCE FLOOD HAZARD'.
- ZONING_CONFLICT: data centers are not allowed in Fremont district C-R.
- ZONING_SECONDARY_SOURCE: the Fremont rule comes from a secondary source; get it in writing from the city.
- Sec. 48E 0.30 rate assumes prevailing-wage and apprenticeship compliance; without it the rate is 0.06.
- BESS construction starting after 2025-12-31 must pass the prohibited-foreign-entity (FEOC) material-assistance test; cell sourcing is unverified.

## Top 5 comparison

| Rank | Building | Place | MW | Sq ft | Height p95 / median (m) | Air-permit flag | Looks like a warehouse | Data center zoning | Mid IRR | Mid NPV |
| ---: | :--- | :--- | ---: | ---: | ---: | :---: | :---: | :---: | ---: | ---: |
| 1 | USAS-52380475 | Milpitas, Santa Clara County | 12.3 | 41,590 | 10.5 / 9.0 | no | probably not | allowed | 0.165 | USD 80.7M |
| 2 | USAS-50528785 | San Leandro, Alameda County | 7.8 | 46,746 | 10.0 / 9.4 | no | yes | needs a use permit | 0.152 | USD 43.2M |
| 3 | USAS-51397194 | Fremont, Alameda County | 7.2 | 40,101 | 10.8 / 10.3 | no | yes | **not allowed** | 0.154 | USD 40.6M |
| 4 | USAS-55019820 | Sunnyvale, Santa Clara County | 10.0 | 108,370 | 13.6 / 10.9 | no | probably not | needs a use permit | 0.130 | USD 34.9M |
| 5 | USAS-59027903 | San Jose, Santa Clara County | 6.1 | 43,349 | 11.8 / 11.3 | no | yes | needs a use permit | 0.146 | USD 30.0M |

Ranked by base-case NPV, with at most one site per feeder and per substation bank so no two sites claim the same megawatts.

## Key assumptions

| Input | Low | Mid | High |
| :--- | ---: | ---: | ---: |
| Rent (USD per billable IT kW-month, power separate) | 170.0 | 200.0 | 235.0 |
| Occupancy (decimal) | 0.85 | 0.92 | 0.96 |
| Conversion CapEx per IT MW | USD 11.5M | USD 13.0M | USD 15.0M |
| Purchase price (USD per sq ft) | 240.0 | 340.0 | 500.0 |
| Exit cap rate (decimal) | 0.065 | 0.070 | 0.080 |
| Discount rate (decimal) | 0.090 | 0.100 | 0.120 |

- CBRE H1 2026: Silicon Valley asking 200-275 USD/kW-mo at 250-500 kW; discounted here for 3-15 MW wholesale blocks.
- Turner & Townsend 2025-26 index: Silicon Valley 13.3 USD/W new-build; 2026-27 index: AI facilities 14-16 USD/W; less shell already in place.
- Kidder Mathews 2025-2026 East Bay industrial comps: 238.59 / 495.32 / 592.60 USD/sq ft.
- Occupancy, recovery share, opex, exit cap and discount rates are analyst assumptions pending IC review.

## Sources

- PG&E GRIP Load ICA (https://services2.arcgis.com/mJaJSax0KPHoCNB6/arcgis/rest/services/DRPComplianceRelProd/FeatureServer/3)
- PeeringDB public REST API (/api/fac, /api/netfac)
- FEMA / ORNL / USGS USA Structures (CC BY 4.0)
- FEMA National Flood Hazard Layer
- USGS Seismic Design Web Service (ASCE 7-16 mapped MCE_G PGA)
- NOAA/FAA ASOS hourly METAR via Iowa Environmental Mesonet
- EPA AQS AirData annual concentration by monitor
- NCES EDGE public (2024-25) and private (2023-24) K-12 school locations
- HIFLD Hospitals (FEMA RAPT mirror)
- PG&E Electric Schedule B-20, Cal. P.U.C. Sheet No. 61081-E, Advice 7846-E, effective 2026-03-01 (https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_B-20.pdf)
- USGS 3DEP LiDAR point clouds, AWS Open Data (s3://usgs-lidar-public)
- US Census Bureau Geocoder

---

*Drafted by Claude (Anthropic), based on the direction of Shixuan Sun.*
