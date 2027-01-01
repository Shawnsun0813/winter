# DIAGNOSTICS.md — Empirical Telemetry & Gap Log (`orbital_lab` v2.5 for A1, v2.0 for A2)

> Record empirical measurements, missing optional API keys, cloud decks, station lags, and dark/enclosed plants here. **Do NOT delete sites or halt `P0` when documenting a gap.**

---

## 1. Environment & Optional Key Status
Run dates: `2026-12-31` (P0, P0.5 calibration patch, P1, then the v2.5 upgrade of A1 with detection rates) and `2027-01-01` (silent-night rule, 2026 quarterly reports, frozen forecast for 2026Q4). Python 3.12.8 in `.venv`. The v2.5 results are in section 6.

| Component | Status | Notes / Attribution |
| :--- | :--- | :--- |
| Element84 Earth Search (`sentinel-2-l2a`) | OK | Zero-key. Contains modified Copernicus Sentinel-2 data |
| EPA AirData AQS (`hourly_42401_{YEAR}.zip`) | OK, lagged | Files dated 2026-07-13. Burns Harbor monitor ends 2026-04-01 (UTC). Yearly caches are 0.05 to 0.47 MB |
| EPA AirNow API (`AIRNOW_API_KEY`) | OK since 2026-12-31 | Live hourly SO2 at Cleveland, Dearborn, Miami and Hayden (`diagnostics/a1_live_feeds.csv`, command `check-live`). **No monitor reports near Burns Harbor**, the only benchmark site whose window is recent enough to use it, so no estimate uses AirNow yet |
| EEA download service (EU SO2) | OK | Verified (E1a) to 2025-12-31, up-to-date (UTD) for 2026. Files are stamped UTC+1 and are converted |
| EEA station metadata CSV | BLOCKED (HTTP 403) | Station coordinates came from a Zenodo copy of EEA data (record 14513586, CC BY 4.0), matched by yearly SO2 averages (about 0.01 ug/m3 apart) |
| NASA FIRMS VIIRS (`NASA_FIRMS_MAP_KEY`) | OK since 2026-12-31 | Night fires 2018 to today. Finished years from NASA's yearly country files (no key), the rest from the keyed API. Two traps found and fixed: the quick archive starts 2026-10-01 and returns empty tables for older days without an error; and on 2027-01-01 the yearly file for 2026 did not exist yet (404), which would have looked like a stop now that silence counts |
| Michigan WARN register | OK | 134 notices, 2024-11-19 to 2026-12-16. Dearborn's 2025 notice is not among them |
| Indiana WARN register | OK | 1,024 dated notices back to 2008, 11 about atlas plants, none newer than 2022 |
| Allegheny County breakdown report (PDF) | OK | One real filing read: Edgar Thomson, 2025-02-23. Released through a public-records request, there is no open list |
| Arizona DEQ excess emissions (`azdeq.gov`) | **BLOCKED (HTTP 403)** | Would cover Miami and Hayden. Refuses scripts; not worked around |
| Michigan EGLE air file for Dearborn (`SRN A8640`) | Reachable, not used | Dated compliance letters only, nothing after December 2024, no excess-emission type |
| Earth-i SAVANT monthly articles | OK | Free text articles. All 25 months with a published number were re-read and confirmed |
| SEC 10-K filings (FCX, SCCO, CLF, year 2025) | OK | Used for capacities and for the check in 6.4 |
| FCX 10-Q reports, 2025Q1 to 2026Q3 | OK | Six PDFs from the company's public file server. They give no smelter tonnes, only words (6.8) |
| SCCO quarterly releases, 2025Q1 to 2026Q3 | **Second hand** | `www.sec.gov` and `southerncoppercorp.com` answer scripts with HTTP 403; not worked around. The figures were read from a search engine's copy of the SEC exhibits and cross-checked by sums and stated percentages. **Worth one look at the originals by a person** |
| Peruvian ministry of mines (MINEM) | Not reachable for smelter data | No smelter table found. The one Ilo figure for 2026Q1 comes from a Peruvian newspaper that quotes the ministry |
| Wind | OK | Airport ASOS/METAR via Iowa Environmental Mesonet; Open-Meteo ERA5 for Miami, Hayden, Huelva (no airport configured) |
| `adsb.lol` Archive (`>= 2023-11-19`) | OK | GitHub release files read by HTTP Range. The adsb.lol website itself returns 403 to scripts and was not used |
| Aircraft types | OK | Mictronics database via `wiedehopf/tar1090-db`, 9 MB, one download |
| Planetary Computer (`sentinel-1-rtc`) | OK | Zero-key. 4,063 passes read, 1 unreadable. Access tokens are stripped from logs |

## 2. A1 Ground-Truth Benchmark Telemetry
"Hot" = at least one 20 m pixel that passes all four tests: TAI >= 0.32, B12 >= 0.35, SWIR slope `NHI_SWIR` >= 0.30, and B12 at least 0.10 above the 90th percentile of the ring. The last two were added in P0.5 (section 2.3). Pass-level data: `diagnostics/a1_benchmark_passes.csv`.

| Site | Window | Clear S2 Passes | Downwind $\text{SO}_2$ Hours | Observed Regime vs Official Event | Notes |
| :--- | :--- | :---: | :---: | :--- | :--- |
| `MT_ASTURIAS_BF_B` | `2025-06-01..2026-05-01` | 40 of 191 (16 hot) | 467 | **Detected.** Third straight cold clear day 2025-12-06, before the 2026-02-13 announcement | Measured at Gijon (Verina), see 2.1 |
| `CLF_BURNS_HARBOR_BFC` | `2026-12-01..2026-12-30` | 2 of 7 (2 hot) | 0 | **Not detected / inconclusive.** Heat still present 2026-12-25 | See 2.2 |
| `CLF_CLEVELAND_C6` | `2024-09-15..2025-07-31` | 18 of 142 (12 hot) | 234 | **Detected.** Hot 2024-10-05, no hot pixels 2024-10-12 to 2025-04-30, hot again from 2025-05-10 | Heat returned 69 days before the planned 2025-07-18 restart |
| `CLF_DEARBORN_BF` | `2025-07-01..2025-12-31` | 12 of 47 (3 hot) | 255 | **Detected.** Last hot 2025-07-24, no hot pixels on 9 clear passes from 2025-09-05 | No clear pass for 43 days in between |
| `FCX_MIAMI_AZ` | `2025-01-01..2025-04-30` | 15 of 26 (10 hot) | 37 | **Partly.** No hot pixels 2025-03-04 to 2025-03-29, hot again from 2025-04-08 | Suggests the Q1 outage fell in March |
| `ASARCO_HAYDEN_AZ` | `2025-01-01..2025-12-31` | 57 of 86 (0 hot) | 192 | **Reads idle, correctly.** SO2 excess 1.55 ppb (2018) to -0.10 ppb (2025) | False alarms fell from 12 to 0. One pass (2025-02-02) still scores 0.999, just under "hot". While running in 2018 only 2 of 15 passes were hot, so a cold optical reading here proves little by itself |
| `FCX_ATLANTIC_HUELVA` | `2022-04-01..2022-06-30` | 12 of 19 (0 hot) | 220 | **Blind.** Corrected 2026-12-31: SO2 does not show the outage either, see 6.2 | Enclosed roof: 0 of 11 passes hot even before the outage. The earlier "SO2 yes" (excess 1.75 to 0.50 ug/m3) rested on one unusually high quarter |
| `FCX_GRESIK_PT_SMELTING` | `2023-05-01..2023-07-31` | 20 of 36 (0 hot) | N/A | **Blind.** 0 of 35 passes hot after restart too | No open SO2 feed. Equity `0.1926 -> 0.3218` is unit-tested; the switch falls outside this window |

SO2 excess = median over days of (downwind median minus upwind background, trailing 7 days).

### 2.1 Gijon (Verina) BF-B: readings
- **Coordinate corrected (2026-12-31).** `SPEC.md` and `config/a1_ground_truth_events.yaml` now use `43.52463, -5.73583`, Gijon (Verina), and the v2.5 `PLAN.md` and `CONSTITUTION.md` agree.

| Point tested, 2025-01-01..2025-09-17 | Circle | Clear passes with hot pixels | Verdict |
| :--- | :---: | :---: | :--- |
| `43.5554, -5.9045` first SPEC point (Aviles works) | 500 m | 6 of 36 (P0 rule), 1 or 2 weak pixels | No blast furnace there |
| `43.5435, -5.7010` approximate point in the P0.5 order | 100 m / 500 m | 0 of 37 / 2 of 38 | 3.5 km from the furnace, close to the SO2 monitor |
| `43.52463, -5.73583` OpenStreetMap "horno alto B" | 100 m / 500 m | 18 of 22 / 24 of 24 | **Used** |

| Period | Clear passes | Hot | Hot share |
| :--- | :---: | :---: | :---: |
| 2025-01-01..2025-09-17 (running) | 22 | 18 | 0.82 |
| 2025-09-18..2026-02-12 (restart attempts) | 18 | 5 | 0.28 |
| 2026-02-13..2026-05-01 (cold shutdown) | 11 | 1 | 0.09 |

- Hot dates after 17 Sep: 2025-10-02, 10-15, 10-17, 11-09, 12-28, 2026-02-24. They fit restart attempts but do not prove them.
- Trade press had already reported the failed restarts by 2025-12-11. The satellite leads the **company announcement** by 69 days, but the **press** by only 5.
- SO2 could not see this furnace: excess was 0.50 ug/m3 while running, under the 1.0 minimum. Furnace A and other sources share the air.

### 2.2 Burns Harbor BF-C: readings
| Pass (UTC) | Clear ring | Reading at BF-C |
| :--- | :---: | :--- |
| 2026-12-05, 12-10, 12-15, 12-20 | 0.00 | Cloud |
| 2026-12-12 16:51 | 0.999 | Hot: TAI 0.94, B12 0.99, 4 hot pixels (before the leak) |
| 2026-12-18 | no pass | Leak reported |
| 2026-12-25 16:51 | 0.997 | Hot: TAI 0.99, B12 saturated at 1.51, 12 hot pixels |
| 2026-12-27 | 0.00 | Not usable |
| 2026-12-30 16:51 | 0.184 | Rejected as cloudy. Weak hot points are visible beside both C and D |

- The 25 Dec heat is one large patch **between** furnaces C and D (137 m apart). It cannot be assigned to C, so the 2026Q4 estimate (section 6.5) must **not** be read as "C is running".
- VIIRS saw 60 night detections on 25, 28 and 30 Dec (up to 9.87 MW). Its 375 m pixels cover both furnaces, so they are logged, not used.
- SO2: 0 hours. The archive ends 2026-04-01, and with the live key AirNow has no monitor near the plant.

### 2.3 P0.5: desert false alarms, tuned on one set and tested on another
**Rule.** A pixel must also show a rising short-wave slope, `(B12 - B11) / (B12 + B11) >= 0.30`, and stand out from the ground around it, `B12 - P90(ring B12) >= 0.10`.

**Tuning set (2021 only):** Hayden (idle), Miami, Dearborn, Cleveland C-6, Gijon BF-B, and 12 empty-ground circles 3 km from the first three. Values were frozen before any validation plant was scored. Choice rule: zero alarms at idle Hayden, then most furnace hits, then the middle of the stable range. In-sample, Hayden went from 51 to 0 of 52 passes scored "running".

**Validation set (untouched, 2025-12-01..2026-11-30):** 10 plants and 40 empty-ground circles 3 km away. Nothing was changed afterwards.

| Plant | Core hot, old rule | Core hot, new rule | Empty ground hot, old rule | Empty ground hot, new rule |
| :--- | :---: | :---: | :---: | :---: |
| Altonorte, Chile (arid) | 66 of 71 | 63 of 71 | 1 of 288 | 1 of 288 |
| Chuquicamata, Chile (arid) | 54 of 74 | 52 of 74 | 0 of 299 | 0 of 299 |
| Ilo, Peru (arid) | 24 of 24 | 24 of 24 | 0 of 107 | 0 of 107 |
| Mount Isa, Australia (arid) | 41 of 57 | 36 of 57 | 39 of 225 | 2 of 225 |
| Garfield, Utah (arid) | 23 of 66 | 14 of 66 | 1 of 276 | 1 of 276 |
| Caletones, Chile | 32 of 38 | 32 of 38 | 0 of 302 | 0 of 302 |
| Port Kembla, Australia | 42 of 42 | 42 of 42 | 64 of 224 | 0 of 224 |
| Vanderbijlpark, South Africa | 46 of 46 | 46 of 46 | 34 of 267 | 25 of 267 |
| Lazaro Cardenas, Mexico | 39 of 40 | 39 of 40 | 3 of 203 | 0 of 203 |
| Kansanshi, Zambia | 25 of 26 | 25 of 26 | 5 of 205 | 2 of 205 |
| **All** | **0.810** | **0.771** | **0.061** | **0.013** |

- 22 of the 31 remaining empty-ground alarms are one fixed spot east of Vanderbijlpark, near `-26.6596, 27.8538`. That looks like a real heat source. Without that circle the rate is 0.004.
- **The slope test does nearly all the work.** On its own it gives the same 31 alarms. The contrast test removed 1 of 147 alarms on its own and costs some true hits. It is kept because it was ordered, and it cleared Hayden's last alarm in the 2021 set.
- **Cost:** Garfield loses 9 of its 23 hot passes.
- **Limit of the test:** empty ground is not an idle smelter. The one documented desert outage found is below.

**Blind outage test, Altonorte (Atacama desert, 2025).** Bloomberg reported the halt on 2025-03-25, and trade press on 2025-04-30 said maintenance would run into May.

| Dates (2025) | Clear passes | Hot |
| :--- | :---: | :---: |
| 5 Jan to 13 Mar | 15 | 14 |
| 16 Mar to 30 Apr | 9 | **0** |
| 5 May to 28 Aug | 23 | 21 |

- The first cold pass, 2025-03-16, came 9 days before the press report. One cold pass is weak evidence; the second was 2025-03-21.
- The old rule would also have read those 9 passes as cold, so this confirms the detector and not the new gates. No published restart date was found.

### 2.4 P0.5: can 20 m pixels tell neighbouring furnaces apart?
60 m x 60 m boxes, about 9 pixels each. Data: `diagnostics/a1_unit_separation_passes.csv`.

| Pair | Shared clear passes | Both hot | Only first | Only second | Neither |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Burns Harbor C vs D (2025-01-04..2026-12-25) | 61 | 40 | 4 | 14 | 3 |
| Burns Harbor C vs the ground between C and D | 62 | 38 | 6 | 9 | 9 |
| Dearborn south box vs north box (2025) | 21 | 3 | 6 | 1 | 11 |

- **Burns Harbor: no, still limited by shared heat.** The ground between the furnaces is hot in 49 of 65 passes and tracks C's brightness (rank correlation 0.69). C's box shows 5 hot pixels on 2026-12-25, a week after the reported leak. No clear pass exists with one furnace known to be on and the other known to be off, so separation cannot be proven.
- **Dearborn: yes, for on versus off.** The south box was hot on 9 of 11 passes up to 2025-07-22 and on 0 of 11 from 2025-07-24. No map object marks the furnace; the boxes sit on the two spots that glowed most in 2021.

## 3. A1 Global Observability Atlas Summary (`40–50` Non-China Plants)
**Global Ex-China Blast Furnace & Primary Copper Smelter Atlas (N=50).** 50 plants in, 50 rows out. Window `2025-12-01..2026-11-30`. 31 steel sites, 19 copper smelters.

| Tier | Plant Count | Share of Denominator | Primary Blind-Spot Cause |
| :--- | :---: | :---: | :--- |
| `TIER_1_SWIR_CLEAR` | 45 (31 steel, 14 copper) | 0.90 | N/A |
| `TIER_2_SO2_AUGMENTED` | 2 (Hayden, Huelva) | 0.04 | Idle smelter; enclosed roof |
| `TIER_3_DARK_ENCLOSED_BLINDSPOT` | 3 (Gresik, Naoshima, Dahej) | 0.06 | Little or no visible heat + no open SO2 feed |

- **`plant_complex_heat_visible` (true for the 45 Tier 1 plants) is about the plant, not one furnace.** Dearborn is true (11 of 21 clear passes hot) with its blast furnace mothballed; the heat comes from a spot about 360 m from the measuring centre. The `tier` column stays because `CONSTITUTION.md` and `SPEC.md` require it.
- Tiers did not change with the P0.5 rule: 45 / 2 / 3 before and after.
- **Huelva is Tier 2 only because a monitor stands within 10 km.** Its SO2 reads the same running and stopped, so it is not used (6.2). In practice Huelva is as blind as Gresik.
- Copper smelters mostly glow at their slag dumps, not at the furnace.
- Clear-sky share runs from 0.14 (Dofasco) to 0.84 (Chuquicamata). Tier 1 median is 0.27.
- Borderline: `LS_ONSAN` (4 of 32 hot, TAI P90 0.6025 against a 0.60 cut), `KRAKATAU_POSCO` (2 of 13 hot) and `RIO_GARFIELD` (14 of 66 hot).
- SO2 monitors: 17 of 50 plants have one within 10 km. European distances use stations that reported SO2 in 2022 or later. Fos, Duisburg, Hamburg, Glogow and Ronnskar have none within 15 km in that source.
- Smelter operating status was not verified, apart from Hayden (idle).

## 4. A2 Dual-Series Orthogonal Check (`ADS-B` vs `Sentinel-1 SAR`)
| Site | `ADS-B` Date Coverage | `SAR` Passes (`ENL`) | Separation Verified (No Blending) | Notes |
| :--- | :--- | :---: | :---: | :--- |
| `BA_MOSES_LAKE_STORAGE` (`KMWH`) | 2023-11-19..2026-12-28 | 648 dry of 890 (1,623) | Yes | **Matches aerial photos**, see 4.2. No flight was ever caught on its field |
| `BA_RENTON_RAMP` (`KRNT`) | 2023-11-19..2026-12-28 | **Rejected** (172, needs 600) | Yes | Three largest aprons together are too small. Flights only |
| `BA_PAINE_FIELD_EVERETT` (`KPAE`) | 2023-11-19..2026-12-28 | 734 dry of 1,086 (1,765) | Yes | Radar flat, no clear story. Not checked against photos |
| `BA_BOEING_FIELD` (`KBFI`) | 2023-11-19..2026-12-28 | Not planned in SPEC | Yes | All 16 deliveries seen left from here |
| `TSLA_GIGA_TEXAS_LOT` | N/A (Auto) | 104 dry of 126 (1,100) | Yes | From 2022-07-03. Staff and new cars share the lots, so this is not a clean inventory signal |
| `PORT_ZEEBRUGGE_ICO_RORO` | N/A (Marine) | 1,448 dry of 1,961 (5,752) | Yes | From 2017-01-03. Brightest in 2026. Not checked against port data |

The two series share no field, file or chart axis. `DualSeriesA2Output` refuses any extra field, and a test checks that A2 code never imports A1.

### 4.1 Flights: what the archive allowed
- **How a 1 to 4 GB daily archive was read under 25 MB.** Each archive holds 48 half-hour position files, and each opens with a picture of every aircraft. Only those opening pictures were read, 32 per day (14:00 to 05:59 UTC), on one day in five. All 228 sampled days were available. Largest day 10.8 MB; **1,818 MB over all days together.**
- **Test flights pass a real-world check.** Average per sampled day around the machinists' strike (2024-09-13 to 2024-11-04):

| 2024-07-18..09-12 | Strike | 2024-11-06..2025-01-15 |
| :---: | :---: | :---: |
| 3.45 (11 days) | **0.82** (11 days) | 3.07 (14 days) |

- **Which airport is mostly unknown.** 663 of 807 test flights (0.82) were first seen already in the air. Each site's `low` counts only flights caught at that field; `high` adds all the unknown ones. Use the four-site total, not single airports.
- **Deliveries are not usable as a count.** 16 were seen in total, 3 of them in 2025. Boeing reported 600 deliveries in 2025, 88 of them 787s from South Carolina, so about 100 should have left Washington on the 73 sampled days. The `mid` estimate (0.50 a day in 2025) is also far below the real rate of about 1.4.
- First version of the routine-operator list wrongly hid 6 United and Southwest deliveries. It was corrected after looking at them: each aircraft started on the ground at Boeing Field and had not been seen elsewhere that day.
- 6 of 228 days had missing half-hours. 3 of about 7,200 opening pictures were cut short.

### 4.2 Radar: Moses Lake against aerial photos
| Median brightness (dB) | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Main apron | -20.1 | -20.1 | -19.7 | -4.7 | -4.7 | -4.7 | -4.2 | -7.1 | -18.8 | -19.7 |

- USDA photos: no jets in July 2017, one in July 2019, packed in July 2021 and July 2023.
- The jump comes in 2019Q4, and the apron is dark again by 2025Q2. That is about 15 dB, against a speckle error of 0.11 dB.
- **Read the dB, not only the Z-score, at a site that stays full.** The Z-score compares each pass with all earlier ones, so it fell from 5.4 to 0.8 while the lot was still packed. Both are in `output/a2_sar_stock_series.parquet`.

### 4.3 Sign-off of v2.0 (2026-12-31). The v2.5 sign-off for A1 is in 6.10
| Check | Result |
| :--- | :--- |
| Full gate, three engines | 105 passed; 100% of 494 statements (`geometry` 68, `pyrosmelt.engine` 247, `aeroport_sar.engine` 179) |
| Atlas rows | 50 in, 50 out: 45 / 2 / 3 |
| Benchmarks | 8 of 8 sites run; Gijon and Burns Harbor in sections 2.1 and 2.2 |
| Optional keys | Unset at this point, both fell back and were logged. Set later the same day, see 6.10 |
| SO2 monitor within 10 km | 17 of 50 plants |

## 5. Implementation Decisions Where the Spec Was Silent, Ambiguous or Not Achievable
| # | Topic | What was done | Evidence |
| :---: | :--- | :--- | :--- |
| 1 | Optical score | The same pixel must pass both TAI and B12, and the B12 ramp starts at 0.20. PLAN thresholds 0.08 / 0.32 / 0.35 are unchanged | Known-off passes scored "running" fell from 15 of 26 to 2 of 26 (Gijon, Cleveland, Dearborn). True hits fell from 0.965 to 0.895. Tuned on these same sites, so expect worse elsewhere |
| 2 | Desert false alarms | **Fixed in P0.5** with the slope and contrast gates | Section 2.3 |
| 3 | Tier 1 cut | TAI P90 >= 0.60, B12 P90 >= 0.35 and, since P0.5, gated heat P90 >= 0.50, at least 6 clear passes | Running benchmark sites reach 0.93+, idle Dearborn 0.48, Hayden 0.46 |
| 4 | `<250 KB` per pass | Enforced on decoded pixels. The network cost is about 2 MB per clear pass | Smallest readable blocks: B11 1,386 KB, B8A 286 KB, B12 271 KB, SCL 4 KB |
| 5 | `-0.1` offset | Not subtracted: Earth Search has already applied it, although its metadata still lists the offset | Open lake water reads 0.003 as delivered, and would read -0.097 if subtracted again |
| 6 | VIIRS | Not used where other hot equipment shares the pixel (Gijon, all Cliffs plants), nor where fires show on fewer than 0.30 of days while running. Since 2027-01-01 a long silence counts too, see 23 | 375 m pixels against 137 m spacing at Burns Harbor. Section 6.2 |
| 7 | SO2 score | Excess divided by the site's own known-running excess; switched off below 1.0 (ppb or ug/m3). Since v2.5 it enters the filter as a very noisy reading (`R_so2` 1.64) | Usable at Hayden only. Huelva withdrawn, see 6.2 |
| 8 | Late-published SO2 | Used for history, flagged `pit_safe: false`. Since v2.5 the flag stays false for every later day, because the filter carries the late reading forward | EPA archive and verified EEA files appear months later |
| 9 | Cloud gaps | **Replaced in v2.5** by the filter: the middle holds its last value and the variance grows by `Q` a day up to `P_max`. The start stays at a neutral 0.50 | A reading now moves the estimate by its weight and never overwrites it, see 6.1 |
| 10 | Satellite timing | Knowledge time = pass + 6 h | Matches a sampled scene (6.2 h) |
| 11 | `a2_aprons.yaml` | Outlines drawn on USDA NAIP photos (Moses Lake, Everett, Tesla) and Sentinel-2 (Zeebrugge); Renton from OpenStreetMap | Looks per site in section 4 |
| 12 | Zeebrugge position | Moved from the approximate `51.34, 3.21` to the ICO car terminal | OpenStreetMap area named "ICO" |
| 13 | Dry gate | Also requires zero snow on the ground, not only no snowfall | Lying snow changes radar brightness |
| 14 | Z-score start | Given only after 12 earlier dry passes on the same orbit | My choice, in `engine_params.yaml` |
| 15 | Radar satellites | Sentinel-1A, B, C and D are pooled within an orbit | Small calibration differences between satellites are not corrected |
| 16 | Shared HTTP helper | Moved to `orbital_core/http_client.py` | A2 must not import from A1 |
| 17 | Date of an official notice | A layoff notice is applied on its stated idle date, not on its filing date | Section 6.5 |
| 18 | Scenes stored only in a paid archive | Skipped and logged (`no_open_file`) | Three found: Hayden 2024-01-09, Huelva 2024-01-16, Hamburg 2024-12-04 |
| 19 | Unequal weight of hot and cold passes | Detection rates per process class in the filter (`PLAN.md` section 4 changed with the user's approval) | Section 6.1 |
| 20 | Form of the update | Three forms were compared on made-up data by how close they came to the exact two-state answer. Chosen before any company report was compared | Section 6.1 |
| 21 | SO2 contrast test (`so2.min_contrast` 0.20) | SO2 is used only where running and stopped days differ. Added after the calibration averages were seen, before any report was compared | Section 6.2 |
| 22 | A Sentinel-2 reading is now hot or cold, not a score between 0 and 1 | A detection rate is only defined for yes or no | Section 6.2 |
| 23 | Strength of a silent-night reading | `R_viirs` x (limit + 1), because each daily reading looks back over the same 16 nights. Same convention as SO2, so there is no new number to tune | Section 6.2 (`PLAN.md` section 4 changed with the user's approval) |
| 24 | What a silent night is | At least two satellites must have delivered data for the region that night. Otherwise the night is skipped: it neither counts nor resets the count | 40 of 1,461 nights skipped in 2023-2026 |
| 25 | Hayden has no silence limit | It passes the 0.30 gate, but has no running days in 2021-2022 to measure a limit on. Borrowing Miami's would break the rule | Section 6.2 |
| 26 | Quarterly check when a company gives only words | The words are stored as a state ("running", "reduced rates") and compared with our activity. Blind plants make no claim and are not scored | Section 6.8 |
| 27 | Frozen forecast | Written once by `freeze-forecast`, never overwritten. `verify-gates` checks its fingerprints on every run | Section 6.9 |

## 6. A1 v2.5: Filter, Tonnes, Official Notices, SAVANT

### 6.1 The filter, in plain words
One number per plant and day, `z` (0 = off, 1 = running), plus how unsure we are (`z_var`).

| Step | Formula | Meaning |
| :--- | :--- | :--- |
| Every day | `P = min(P_max, P + Q)` | Without a reading, only the uncertainty grows. The middle does not move |
| What a sensor should show | `y = p_false + (p_det - p_false) z` | A running plant is seen hot on about 9 of 10 clear passes, not on all |
| Each new reading | `z` moves toward the state that explains the reading, by a weight that depends on how surprising it is | See the table below |
| Range | `z +/- 1.645 sqrt(P)`, cut to 0..1 | Stated 90 percent range |

**One cold pass is weak proof, several in a row are strong proof** (copper, one pass every 5 days, plant believed to run):

| Cold passes in a row | 1 | 2 | 3 | 4 |
| :--- | :---: | :---: | :---: | :---: |
| New filter | 0.88 | 0.40 | 0.17 | 0.05 |
| Exact two-state answer | 0.87 | 0.38 | 0.06 | 0.01 |
| Old filter | 0.69 | 0.57 | 0.47 | 0.37 |

- One hot pass after a stop lifts the estimate from 0 to 0.53 (exact answer 0.54).
- The uncertainty shrinks by the more cautious of two noise values, so it is never narrower than with the old formula.
- No reading overwrites the estimate. The old `step_state()` with its if/else rules is gone.
- Each reading is used once, on the first UTC day it was known. Same-day readings are applied noisiest first, an official notice last.
- A night fire (VIIRS) is a reading. One night without a fire is not. Only a silence longer than any seen while the plant was known to run becomes a weak daily reading (6.2).

### 6.2 Where the noise values come from
| Value | Set to | Evidence |
| :--- | :---: | :--- |
| `R_swir` | 0.08 | Mean squared error of the heat score on days with a known state (running 0.118, stopped 0.043). Now a floor: it limits how fast the uncertainty shrinks |
| `R_so2` | 1.64 | Measured 0.234, times 7, because each daily value reuses the same 7-day window |
| `R_viirs` | 0.16 | **Assumed**, twice `R_swir`. Could be measured now that the data is here, but was left as it was: the company reports have been compared already |
| `R_statutory` | 0.0001 | Set by hand: a dated official shutdown |
| `Q` | 0.003 | About one on/off switch per 330 plant-days, from a likelihood test with the old formula. Not tuned again |

**Detection rates.** Measured on 2021-2022 only, on days when the unit was publicly known to run, then frozen. No production figure was used. Inputs and sources: `config/a1_detection_baseline.yaml`. Passes: `diagnostics/a1_detection_passes.csv`. `verify-gates` recomputes them.

| Class | `p_det` | Units (hot / clear passes) |
| :--- | :---: | :--- |
| Blast furnace | **0.907** | Burns Harbor C 32/36, D 34/34; Cleveland C-5 19/26, C-6 56/61; Dearborn 27/30; Indiana Harbor 12/13; Middletown 73/74 |
| Copper smelter | **0.901** | Hamburg 17/20; Caletones 33/33; Miami 59/77; Mount Isa 93/101; Ilo 32/33 |
| SO2 (Hayden) | 0.604 running, 0.009 stopped | 2018 against 2021-2022 |

- `p_false` is 0.013, the share of empty-ground passes that looked hot in P0.5 (2.3).
- Each unit has one vote. **Miami's own rate is 0.77, below its class.** Giving Miami its own rate would raise its tonnes, but the rule is class rates only, so Miami stays somewhat too low.
- The blast-furnace rate comes from Cliffs furnaces only, because only they have dated outage records for 2021-2022.
- Hayden's running year is 2018. It has been idle since late 2019, so 2021-2022 offers no running days.
- **Huelva's SO2 is no longer used.** It averages 0.55 on running days and 0.50 in the stopped quarter 2022Q2, so it cannot tell the two apart. The earlier claim that SO2 caught that outage is withdrawn.
- **The stated range is still too narrow around sudden stops.** Average squared surprise at the benchmark sites is 1.97, where 1.00 would be exact (1.29 with the old filter). Worst: Dearborn 3.28 (heat after the notice date), Gijon 2.03, Miami 1.85. These windows were picked because something happened in them, so calm periods look better.
- **Heat is ignored where it proves nothing.** If fewer than 0.30 of a plant's clear passes were hot while it was known to run, a cold pass says nothing. That switches optics off at Huelva (0), Gresik (0) and Hayden (0.13).

**Night fires (VIIRS): where do they prove that a plant runs?** Share of days with a fire of 1.5 MW or more within 1.5 km. The rule was set on 2021-2022 before any tonnes were recomputed: a plant must pass the same 0.30 gate as the optics.

| Plant | While running | While stopped | Used? |
| :--- | :---: | :--- | :---: |
| Miami | 0.63 | 1 night in March 2021 (turnaround), none from 2025-03-04 to 2025-03-30 | **Yes** |
| Hayden | 0.50 (2018) | 0 in 2021-2022 and in 2025 | Yes, no fires to use |
| Ilo | 0.24 | No dated stop | No, below 0.30 |
| Gresik | 0.02 | No stop in 2021-2022 | No, below 0.30. Using these few fires would have narrowed its range for no good reason |
| Huelva | 0 | 0 | No |
| Dearborn | 0.52 | Last on 2025-07-24, then weak ones on 6 nights in 2026 | No, see below |
| Other Cliffs furnaces, Gijon | 0.41 to 0.63 | Not separable | No, neighbours share the pixels |

- **Dearborn was tried and taken out again.** The six weak nights (1.6 to 2.3 MW) came while the furnace was idle and every clear Sentinel-2 pass was cold, and lifted 2026Q3 from 0.00 to 0.22. Before the idling the fires centred 640 m south of the furnace, so other equipment glows there.
- Even so, the log confirms the date: the last strong night fire and the last hot Sentinel-2 pass both fall on 2025-07-24.
- Older days come from NASA's final archive. Their knowledge time is set to 3 hours after the pass, when the quick version was public.

**Fires that stay away: weak evidence of a stop (since 2027-01-01).** One silent night changes nothing. Only a silence longer than the longest one seen on known-running days of 2021-2022 counts. No day from 2023 or later was used to set the limit. Nights: `diagnostics/a1_silence_calibration.csv`; `verify-gates` recomputes the limit.

| Plant | Fires on at least 0.30 of running days? | No neighbour in the pixels? | Running days in 2021-2022? | Limit |
| :--- | :---: | :---: | :---: | :---: |
| Miami | Yes, 0.63 | Yes | Yes, 549 | **15 nights** |
| Hayden | Yes, 0.50 in 2018 | Yes | **None** | No limit, rule off |
| Ilo | **No**, 0.24 | Yes | Yes | Rule off |
| Gresik, Huelva | **No**, 0.02 and 0 | Yes | Yes | Rule off |
| Cliffs plants, Gijon | 0.41 to 0.63 | **No** | Yes | Rule off |

- Miami's longest silence while running was 2022-07-04 to 2022-07-18, in the monsoon. The longest per quarter from 2021Q3 on: 6, 5, 6, 7, **15**, 9. Counting fires of any strength, or asking for one satellite instead of two, gives the same 15.
- **What it did on real data: very little.** It spoke on 13 nights in four years.

| Silence at Miami | Nights that counted | Quarter average before | After |
| :--- | :---: | :---: | :---: |
| 2025-03-04 to 2025-03-30 (27 nights) | 12 | 0.857 (2025Q1), 0.950 (2025Q2) | 0.854, 0.947 |
| 2026-10-21 to 2026-11-05 (16 nights) | 1 | no run before the rule | 0.959 (2026Q4) |

- **It does not close the gap in 2025Q1** (0.85, where about 0.70 would fit 27 silent nights). That was the hope when the rule was proposed, and it was wrong: two cold Sentinel-2 passes had already pulled the estimate down before the 16th night. The limit was not loosened to get a better result.
- **Its real use is as a backup when clouds hide Sentinel-2.** With the Sentinel-2 passes taken out, Miami on 2025-03-30 reads 0.71 with the rule, and would stay at 1.00 without it.

**Cloud test on a made-up plant that never stops** (daily fires, then a silence caused only by cloud):

| Silent nights | 15 or fewer | 16 | 22 | 30 | 45 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Lowest estimate | no change | 0.97 | 0.82 | 0.63 | 0.39 |
| Quarter average moves by | 0 | about 0 | -0.02 | -0.05 | -0.15 |

- 22 nights is the worst cloud spell at any plant in 2021-2022 (Middletown, December 2022). After it, six nights with fires bring the estimate back above 0.95.
- **Limit of the limit:** it rests on one and a half years at one plant. A cloudy spell longer than 15 nights will come sooner or later. That is why the reading is weak.

### 6.3 Quarterly equity production (thousand tonnes, low / mid / high)
Steel is hot metal, copper is anode. Full table since 2023Q1: `output/a1_quarterly_signals.yaml`.

| Quarter | CLF | FCX | SCCO |
| :--- | :---: | :---: | :---: |
| 2025Q3 | 1,385 / 3,680 / 3,965 | 40 / 109 / 164 | 26 / 87 / 97 |
| 2025Q4 | 1,484 / 3,533 / 3,885 | 41 / 110 / 164 | 43 / 97 / 97 |
| 2026Q1 | 1,158 / 3,458 / 3,910 | 41 / 107 / 160 | 39 / 95 / 95 |
| 2026Q2 | 1,212 / 3,494 / 3,851 | 39 / 106 / 162 | 33 / 96 / 96 |
| 2026Q3 | 1,235 / 3,537 / 3,929 | 42 / 110 / 164 | 26 / 97 / 97 |
| 2026Q4 (frozen forecast, 6.9) | 1,602 / 3,343 / 3,892 | 39 / 108 / 164 | 27 / 97 / 97 |

- `low` and `high` add up the lows and highs of all units, as if every unit were wrong in the same direction. That is cautious.
- A new reading arrives on only 0.03 to 0.12 of days for CLF, 0.01 to 0.13 for SCCO, and 0.21 to 0.35 for FCX (Miami's night fires; silent-night readings are 13 of them in four years).
- **SCCO 2026Q3 and 2026Q4 rest on one clear pass each.** Their mid of about 1.00 is mostly carried forward.
- **Only Miami is seen inside FCX.** Huelva and Gresik are a constant 0.50 with no reading behind them: 54 of FCX's 110 thousand tonnes in 2026Q3. Read the FCX range, not its mid.

**Ranges before and after the detection rates** (average width, activity 0 to 1). Night fires changed Miami only:

| | Old | New |
| :--- | :---: | :---: |
| Gresik | 1.00 | 1.00 |
| Huelva | 0.78 | 1.00 |
| Ilo (SCCO) | 0.51 | 0.64, wider in all 16 quarters |
| Miami | 0.49 | 0.52, then 0.29 with night fires on 1,065 days |
| Seven Cliffs furnaces | 0.41 to 0.65 | 0.56 to 0.70 |

- The uncertainty itself (`sqrt(z_var)`) did not shrink in any of the 176 unit-quarters.
- The visible range is narrower in 20 of 176, 7 at Miami and 13 at Cliffs. There the middle moved closer to 0 or 1, and the range is cut off at those limits.

### 6.4 Out-of-sample check against company reports: levels closer, yearly changes still NOT reliable
Rates frozen first, then compared with the FCX and SCCO 10-K filings for 2023-2025. **Compared three times:** with the detection rates, after the NASA key added Miami's night fires, and after the silent-night rule. No existing number in `engine_params.yaml` changed in between; the silence limit was added and comes from 2021-2022 fires only. Thousand tonnes of anode at 100 percent ownership. Data: `diagnostics/a1_report_check.csv`, command `check-reports`.

| Smelter | 2023 ours (range) / reported | 2024 ours (range) / reported | 2025 ours (range) / reported |
| :--- | :---: | :---: | :---: |
| Miami | 211 (154 to 222) / **222** | 220 (162 to 222) / **214** | 210 (153 to 217) / **209** |
| Ilo | 376 (144 to 386) / **363** | 383 (133 to 387) / **359** | 376 (155 to 386) / **305** |
| Huelva (no reading) | 150 (0 to 300) / **262** | 150 (0 to 301) / **248** | 150 (0 to 300) / **249** |
| Gresik (no reading) | 199 (0 to 398) / **251** | 200 (0 to 399) / **398** | 199 (0 to 398) / **230** |

| Test | Old filter | Detection rates | Plus night fires and silence | Guess "always at full capacity" |
| :--- | :---: | :---: | :---: | :---: |
| Average miss, Miami and Ilo | 0.155 | 0.114 | **0.068** | 0.084 |
| of which Miami | 0.236 | 0.118 | 0.026 | 0.033 |
| of which Ilo | 0.074 | 0.111 | 0.111 | 0.134 |
| Average miss, all four | 0.282 | 0.229 | 0.206 | **0.198** |
| Yearly direction right, Miami and Ilo | 1 of 4 | 2 of 4 | 2 of 4 | no claim |
| Reported number inside our range, all four | 8 of 12 | 11 of 12 | 11 of 12 | no range |
| FCX mid against reported (2023, 2024, 2025) | -0.45, -0.39, -0.32 | -0.32, -0.29, -0.23 | -0.25, -0.25, -0.20 | +0.12, +0.11, +0.22 |
| SCCO mid against reported (2023, 2024, 2025) | 0.00, +0.05, +0.17 | +0.04, +0.07, +0.23 | same | +0.06, +0.08, +0.26 |

- **It now beats the simplest guess at the two smelters we can see, by a little.** Six smelter-years are too few to call that proven, and over all four smelters the guess still wins.
- **Part of it is no surprise:** with night fires Miami reads 0.95 to 0.99 for each year, so the estimate moves close to the guess itself.
- **Yearly direction is still a coin toss** (2 of 4).
- **FCX stays 0.20 to 0.25 too low** because Huelva and Gresik are unknown and enter at half capacity.
- **SCCO got slightly worse.** Ilo was seen hot on 106 of 109 passes, so the filter says "running". Reported output still fell by 0.15 in 2025. Heat shows on or off, not how much is melted.
- **Over half of the first FCX gain is not better sight.** In the detection-rate step, 0.53 to 0.63 of it comes from Huelva moving to "unknown" (0.50) once its SO2 was dropped, the rest from Miami.
- **11 of 12 inside the range is a weak pass**, because the ranges are wide, and six of the twelve are blind plants with a range of 0 to full capacity. The miss is Miami 2023.
- **Levels are partly circular.** Miami's capacity (222) is its own 2023 reported output, and Ilo and Gresik capacities also come from company filings. SAVANT uses 180 for Miami; with that, Miami would be 0.23 too low in 2023. The yearly direction does not have this problem.
- The silent-night rule moved the average miss at Miami and Ilo from 0.069 to 0.068. That is noise, not an improvement to claim.
- CLF does not report iron output per furnace, so CLF tonnes have no outside check here.

### 6.5 Benchmark sites and the official notice
Average of low / mid / high over the quarter, shown for the quarter with the event.

| Site | Quarter | Estimate | Reading |
| :--- | :---: | :---: | :--- |
| Gijon BF-B | 2025Q3, 2026Q1, 2026Q2 | 0.48/0.98/1.00, 0.02/0.23/0.70, 0.00/0.00/0.46 | Decline and shutdown visible |
| Cleveland C-6 | 2025Q1, 2025Q3 | 0.00/0.04/0.70, 0.48/1.00/1.00 | Outage and restart visible |
| Dearborn | 2025Q3, 2025Q4 | 0.20/0.53/0.81, 0.00/0.00/0.55 | Idle visible, see below |
| Miami | 2025Q1, 2025Q2 (April only) | 0.58/0.85/0.94, 0.60/0.84/0.95 | March stop visible, dated by night fires: 2025-03-04 to 2025-03-30 |
| Hayden | 2025Q4 | 0.00/0.00/0.67 | Idle, from SO2 alone |
| Huelva | 2022Q2 | 0.00/0.50/1.00 | **Blind.** Was reported as weak evidence before, see 6.2 |
| Burns Harbor C | 2026Q4 (30 days) | 0.32/0.81/1.00 | Not separable from furnace D (2.2) |
| Gresik | 2023Q2 | 0.00/0.50/1.00 | Blind |

**Dearborn, with and without the Michigan layoff notice** (known 2025-03-25, idle date 2025-07-15). Daily data: `diagnostics/a1_statutory_effect.csv`.

| Day or quarter | With notice | Satellite only |
| :--- | :---: | :---: |
| 2025-07-14 | 0.99 | 0.99 |
| 2025-07-15 | 0.00 | 0.99 |
| 2025-07-24 (last hot pass) | 0.74 | 1.00 |
| 2025-09-05 (first cold pass) | 0.26 | 0.44 |
| 2025Q3 average | 0.53 | 0.77 |

- **Side effect of the new filter:** hot passes now count for more, so the heat seen on 22 and 24 July lifts the estimate from 0 back to 0.74 after the notice (0.38 before). It then stays high for six weeks, because no clear pass followed until 5 September.
- **The notice is about a week early.** Sentinel-2 still saw heat until 2025-07-24, and trade press on 2025-07-28 wrote that Cliffs "has commenced plans" to idle. The notice gives the planned date, not the day the furnace cooled.
- `PLAN.md` says to pin the filing date. The notice was filed in March while the furnace ran, so the **idle date** in the notice is used instead.
- **Only one notice is an anchor.** The two excess-emission style events found (Edgar Thomson 2025-02-23, Burns Harbor 2026-12-18) do not officially state a stopped furnace, so they are logged and not applied.
- Notices found in the live registers are never applied automatically. A layoff notice does not say which furnace stops, so each needs a human check first.

### 6.6 SAVANT cross-check: weak agreement
Our capacity-weighted share of inactive smelting (12 smelters, optics only) against Earth-i's published figures. Data: `output/a1_savant_crosscheck.csv`.

| Compared with | Months | Correlation | Average gap (ours minus SAVANT) |
| :--- | :---: | :---: | :---: |
| Rest of world, without China (fair comparison) | 16 | **0.08** (0.14 with the old filter) | -0.03 |
| Global, with China | 25 | 0.58 | +0.01 |

- **0.08 is close to no relationship.** The average level now fits better, the month-to-month moves do not. The 0.58 looks better, but that series includes China, which is not in our atlas, so it is not real support.
- **Named plants: 8 of 12 agree, the same ones as before** (4 of 6 that SAVANT called inactive, 4 of 6 that it called active). 8 more plant-months have no verdict: too few clear passes or optics off.
- Misses: Hamburg 2024-08, Saganoseki 2024-08, Chuquicamata 2024-12, Ilo 2025-04. At Ilo all 6 clear passes were hot while SAVANT reported it inactive.
- 7 of 19 smelters are left out because they rarely look hot: Hayden, Garfield, Huelva, Naoshima, Onsan, Dahej, Gresik.
- 25 of 26 months were found again in the live articles. The other, 2026-05, is derived from a stated change.

### 6.7 Known gaps
| Gap | Effect |
| :--- | :--- |
| CLF: Lake Erie (Stelco) furnace not in the atlas | CLF total is too low |
| FCX: new Manyar smelter in Indonesia not in the atlas | FCX total is too low from 2025 |
| SCCO: La Caridad, Mexico (272,700 t) not in the atlas | SCCO total covers Ilo only |
| Miami and Gresik capacity = highest reported output | Uses later knowledge for earlier quarters |
| Ronnskar, Saganoseki, Naoshima capacity from USGS 2003 | May be out of date. No effect on CLF, FCX, SCCO |
| Ilo equity set to 1.00 | A small Peruvian minority interest is ignored |
| Arizona excess-emission reports (HTTP 403) | No official shutdown reports for Miami and Hayden |
| No AirNow monitor near Burns Harbor | Its December 2026 outage has no SO2 reading, even with the key |
| A silence counts only from the 16th night | A stop at Miami shorter than that is seen only by Sentinel-2. 2025Q1 still reads too high, see 6.2 |
| FCX publishes no quarterly smelter tonnes | Miami, Huelva and Gresik can be checked by level once a year only |
| SCCO publishes quarterly smelting for the whole company only | Ilo and La Caridad (Mexico) cannot be split from company releases, see 6.8 |

### 6.8 Quarterly check against the 2026 reports: too little published to prove much
Order kept: parameters frozen, run, forecast for 2026Q4 frozen (6.9), and only then were the 2026Q1 to 2026Q3 reports read. Nothing was changed afterwards. Data: `diagnostics/a1_report_check_quarterly.csv`. Reported values and sources: `quarterly` block in `config/a1_reported_production.yaml`.

**FCX: no quarterly tonnes exist for any of its smelters.** Six 10-Q reports and three earnings releases were read. They only describe the state in words.

| Smelter | 2026Q1 | 2026Q2 | 2026Q3 | Ours | Verdict |
| :--- | :--- | :--- | :--- | :---: | :--- |
| Miami | No stop mentioned | No stop mentioned | No stop mentioned | 1.00 / 0.95 / 1.00 | Agrees, 3 of 3. Weak: "always on" says the same |
| Gresik | Reduced rates | At capacity by the end of the quarter | Running | 0 to 1, blind | No claim. We missed the slow first quarter |
| Huelva | Running | Running | Running | 0 to 1, blind | No claim |

**SCCO: one number for Ilo and La Caridad (Mexico) together** (copper smelted, tonnes). 2026Q1 is the half-year total minus the second quarter.

| Quarter | Reported, both smelters | Against a year earlier | Against the quarter before | Our Ilo estimate against a year earlier |
| :--- | :---: | :---: | :---: | :---: |
| 2026Q1 | 166,788 | +0.222 | n/a | 0.000 |
| 2026Q2 | 159,027 | +0.082 | -0.047 | 0.000 |
| 2026Q3 | 152,628 | +0.178 | -0.040 | +0.104 |

| Ilo alone, 2026Q1 | Tonnes | Miss |
| :--- | :---: | :---: |
| Reported (ministry figure, quoted by a newspaper) | 91,603 | |
| Ours, mid (range 39,315 to 95,113) | 95,113 | +0.038 |
| Guess "always at full capacity" | 95,113 | +0.038 |

- **The estimate is flat where production moved.** Ilo reads 1.00 in every quarter of 2026, so it made a call in only 1 of 5 comparisons (2026Q3 against a year earlier, right). Company smelting moved between -0.05 and +0.22 in the same quarters. Part of that may be La Caridad.
- **Likely worse in Q2 and Q3** (not scored, because it needs an assumption): if La Caridad kept its first-quarter pace, Ilo made about 84 and 77 thousand tonnes, and ours (96 and 97) is about 0.15 and 0.26 too high.
- The gate prints "5 of 5 claims agree". **Do not quote that as a hit rate:** three are "Miami is running", one is a level equal to the simplest guess, one is a direction. Ten more rows made no claim.
- **Conclusion:** the quarterly reports neither confirm nor refute the tonnes. They do confirm the known limit: heat shows on or off, not how much is melted.

### 6.9 Live forecast for 2026Q4, frozen before the companies report
Written once on **2027-01-01 13:45:44 UTC** to `output/live_forecast/2026Q4/` (`forecast.yaml`, `daily.csv`, `SHA256SUMS`), before the 2026 quarterly reports were opened. The command refuses to write it again, and `verify-gates` fails if the content changes. The fingerprints ignore Windows or Linux line endings, so a plain `sha256sum` on Windows shows other values.

| Thousand tonnes at equity share | Low | **Mid** | High | "Always at full capacity" |
| :--- | :---: | :---: | :---: | :---: |
| CLF, hot metal | 1,602 | **3,343** | 3,892 | 4,171 |
| FCX, anode | 39 | **108** | 164 | 164 |
| SCCO, anode (Ilo only) | 27 | **97** | 97 | 97 |

| Unit | Mid activity | Against 2026Q3 | Note |
| :--- | :---: | :---: | :--- |
| Miami | 0.959 (53.6 thousand t) | -0.041 | Possible short stop, see below |
| Ilo | 1.000 (97.2 thousand t) | 0.000 | **Rests on one clear pass**, 2026-10-10. No direction call |
| Burns Harbor C | 0.895 | -0.105 | 15 days judged stopped. Not separable from D (2.2, 2.4) |
| Dearborn | 0 | 0 | Mothballed |
| Huelva, Gresik | 0.50, blind | n/a | Not scored |

- **Possible short stop at Miami:** no night fires from 2026-10-21 to 2026-11-05 and two cold Sentinel-2 passes in that time; the estimate falls to 0.52 on 2026-11-05. Fires are back on 2026-11-06. No report has confirmed or denied it.
- **How it will be scored** is stored in the file: first published figure, inside the range or not, miss of the mid next to the miss of "always on", and the direction. No parameter may change before the score.
- **What can really be scored in January:** SCCO gives company smelting only, FCX gives words by quarter and smelter tonnes once a year in the 10-K. So 2026Q4 alone can be scored by level only if Ilo is published on its own; Miami by level for the full year 2026.
- **The time stamp is our own.** The outside proof is the date of the commit once it is pushed. Last year FCX reported on 22 January and SCCO on 27 January.
- CLF has no reported iron output per furnace to score against.

### 6.10 Sign-off for A1 v2.5 (2027-01-01)
| Check | Result |
| :--- | :--- |
| Gate 1 (exact command in `TASKS.md`) | 111 passed; 100% of 389 statements (`geometry` 68, `pyrosmelt.engine` 321) |
| Remaining tests | 66 passed; `aeroport_sar.engine` still 100% of 179 |
| `python -m orbital_cli verify-gates --scope a1` | **13 of 13 passed**, exit 0. New: the silence limit follows from the 2021-2022 nights and rarely speaks; the frozen forecast is untouched. The report check now also needs 2026Q1 to 2026Q3 |
| `python -m orbital_cli verify-gates` (both halves) | **Fails, as it should:** 14 of 18. Flights are still one day in five, 3 deliveries in 2025 against 40 needed, no conservation file, no Zeebrugge AIS file |
| Firewall | `tests/test_detection.py` fails if the engine, the adapters or the calibration code mention the reported production file |
| Live keys | Both set and delivering on 2026-12-31. The gate asks for readings less than two days old from both feeds |
| Key safety | Keys live in `.env`, which git ignores. A test at the most detailed log level finds no key in any message |

**What the passed gate means:** the filter and the sums do what the spec says. It does not mean the tonnes are accurate; see 6.4, 6.6 and 6.8.
