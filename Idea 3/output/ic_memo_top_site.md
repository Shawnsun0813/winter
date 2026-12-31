# Investment Committee Memo: 12.3 MW Edge AI conversion, Milpitas, Santa Clara County

**Site** USAS-52380475 at 37.41089, -121.91350 | **Data as of** 2026-12-31T00:00:00Z | **Generated** 2026-12-31T15:23:17Z

> Pre-application screening memo. It does not replace a utility System Impact Study, an appraisal, or legal, tax and engineering advice.

## Recommendation: HOLD UNTIL THE BUILDING TYPE IS CONFIRMED

The numbers pass (base case NPV USD 80.7M, IRR 0.165), but aerial photos suggest this may not be a warehouse. Looks like an office or R&D building in an office park: car parking on all sides, no visible truck docks. Confirm the building type first, or move to the next-ranked site.

| Return (pre-tax, unlevered) | Low | Mid | High |
| :--- | ---: | ---: | ---: |
| Project IRR (decimal) | 0.035 | 0.165 | 0.269 |
| Project NPV | -USD 72.1M | USD 80.7M | USD 249.5M |
| Total CapEx, including purchase | USD 134.3M | USD 154.2M | USD 161.3M |
| NPV gained vs. waiting 36 months for a substation | -USD 6.1M | USD 20.2M | USD 46.0M |
| Billable IT power (MW) | 8.93 | 10.39 | 10.45 |
| Months to energization | 10 | 11 | 12 |

Low, mid and high returns come from three full scenarios. Low stacks every unfavourable input at once; high stacks every favourable one. CapEx and months are listed in numeric order, so the lowest CapEx belongs to the highest-return scenario.

## Why this building

| Test | Result | Threshold |
| :--- | :--- | :--- |
| Load capacity | 12.32 MW on feeder MONTAGUE 2101, 53 m away | >= 3.0 MW, <= 300 m |
| Fiber | 3.4 km to Equinix SV3 - Silicon Valley, San Jose (2 exchanges, 22 networks) | <= 35 km |
| Footprint | 41,590 sq ft, Industrial/Light | 40,000-120,000 sq ft |
| Roof height (exterior) | 10.5 m at the 95th percentile, 9.0 m median | >= 9.5 m (95th percentile) |
| Roof flatness | 1.28 m standard deviation from a flat plane | Information only |
| Flood | FEMA zone X | Not A / AE / V / VE |
| Seismic | PGA 0.74 g, adds USD 623,845-USD 1.0M | Adder applies at >= 0.40 g |

Height source: AWS_3DEP_EPT (CA_SantaClaraCounty_2020, +/- 0.3 m). Interior clear height is lower than exterior roof height, typically by 1 m or more, and must be measured on site.

Aerial check (2026-12-31): Looks like an office or R&D building in an office park: car parking on all sides, no visible truck docks. Source: USGS NAIP Plus aerial imagery (public domain), visual read by Claude, to be confirmed by a person.

## Zoning

| Question | Answer |
| :--- | :--- |
| District (city zoning map) | Milpitas BPRD |
| Data center use | allowed |
| Permit | Permitted use (P), no use permit |
| How sure | read in the city's own code, checked 2026-12-31 |

Three limits matter. (1) All uses must take place inside an enclosed building (B.10.040.B, PDF page 80). (2) Outdoor ground equipment such as tanks, transformers and cooling units is allowed if it is screened, outside the front setback and no taller than the building (C.2.140.D, PDF page 196). (3) Generators are not allowed next to a residential zone or use (same page). Battery storage is not mentioned, so ask the city. The map also lists an overlay named 'Tier 2 Quarter Mile'; ask what it requires.

Source: Milpitas Comprehensive Zoning Ordinance, Table B.10.020-A, PDF page 76 (adopted 2025-09-02, effective 2025-10-02).

The zoning code PDF was only searched for keywords, not read by an AI model. Pages with matches: 56, 76, 78, 80, 91, 138, 196, 210, 212, 286, 331, 332, 333, 443, 450, 452, 453, 457, 460. Some may cover other uses or districts.

## Power

The 12.32 MW figure is the tightest of three published load limits; the **line section** binds.

| Line section | Feeder | Substation bank |
| ---: | ---: | ---: |
| 12.32 MW | 12.41 MW | 12.41 MW |

- Utility analysis date: Jan 2026. Limiting factor on the line: Thermal.
- Hosting capacity is a snapshot, not a reservation. Another customer can take it before an application is filed.
- Putting all of it in this building means 296 W per sq ft of footprint. Liquid cooling, equipment yard space and floor loading all need checking.

## Cooling and billable power

Weather: 87,440 valid hours at SJC (NOAA/FAA ASOS hourly METAR via Iowa Environmental Mesonet). Heat-island allowance: 1.0-4.0 C (planning prior, not measured at this site).

| | Low | Mid | High |
| :--- | ---: | ---: | ---: |
| Annual average PUE | 1.180 | 1.187 | 1.195 |
| Peak PUE (99.6th percentile hour) | 1.349 | 1.364 | 1.379 |
| IT power, annual average (MW) | 10.32 | 10.39 | 10.45 |
| IT power, hottest hours (MW) | 8.93 | 9.03 | 9.13 |

The low case leases only the hottest-hour power. Mid and high assume the battery carries the extra cooling load in those hours.

## Backup diesel air permit (BAAQMD Reg 2 Rule 5)

**Not triggered**: no K-12 school or hospital within 305 m of the building edge, so no delay or Tier-4 cost is added. Day-care centres and homes are not in this screen and can still matter to the air district.

Background air: PM2.5 8.0 ug/m3 (San Jose - Jackson, 2024, 7.1 km away); NO2 11.7 ppb (San Jose - Jackson, 2024, 7.1 km away, incomplete year).

## Tariff and battery

- Tariff: PGE_B20_PRIMARY, rates effective 2026-03-01. Year-1 bill: USD 8.6M-USD 16.2M.
- The model assumes tenants reimburse 0.90-1.00 of that bill.
- Battery: 2.5 MW / 9.9 MWh. Year-1 savings: USD 490,550-USD 492,727.
- Sec. 48E credit at 0.30: USD 1.0M-USD 1.6M. It applies to the battery only, a small part of total CapEx. Energy-community status is not claimed.

## What moves the answer (base case)

| Change | IRR | NPV |
| :--- | ---: | ---: |
| Base case | 0.165 | USD 80.7M |
| No terminal value (10-year cash flows only) | 0.045 | -USD 35.6M |
| Rent 15% lower | 0.131 | USD 35.9M |
| Conversion CapEx 15% higher | 0.144 | USD 58.1M |
| Only 80% of the power bill recovered from tenants | 0.140 | USD 45.9M |
| Utility confirms 25% less capacity | 0.159 | USD 56.1M |
| Building holds only 200 W per sq ft (8.3 MW) | 0.157 | USD 48.8M |

## Open items before a letter of intent

1. File a load application with the utility and get written capacity. This is the largest single risk.
2. Survey clear height, slab, roof structure and column grid.
3. Confirm ownership, tenancy and asking price. None of these are in this screen. Get a written zoning confirmation from the city.
4. Get fiber route quotes; distance to an exchange is not a lit path.
5. Meet the air district on generator count, run hours and nearby homes.

**Flags raised by the engine**

- PARTIAL_HIGH_BAY: the median roof height is 9.0 m; only part of the roof reaches 9.5 m.
- FOOTPRINT_NEAR_LIMIT: 41,590 sq ft is within 0.05 (decimal share) of the 40,000 sq ft limit, which is inside the mapping error; survey the real floor area.
- HIGH_DENSITY: 296 W per sq ft of footprint is above the 200 W review level; the building may not hold this many megawatts.
- FLOOD_NOTE: footprint touches '0.2 PCT ANNUAL CHANCE FLOOD HAZARD'.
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
