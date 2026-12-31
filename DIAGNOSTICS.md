# DIAGNOSTICS.md — Empirical Telemetry & Gap Log (`orbital_lab` v2.0)

> Record empirical measurements, missing optional API keys, cloud decks, station lags, and dark/enclosed plants here. **Do NOT delete sites or halt `P0` when documenting a gap.**

---

## 1. Environment & Optional Key Status
Run date: `2026-12-31` (P0, then P0.5 calibration patch, then P1). Python 3.12.8 in `.venv`.

| Component | Status | Notes / Attribution |
| :--- | :--- | :--- |
| Element84 Earth Search (`sentinel-2-l2a`) | OK | Zero-key. Contains modified Copernicus Sentinel-2 data |
| EPA AirData AQS (`hourly_42401_{YEAR}.zip`) | OK, lagged | Files dated 2026-07-13. Burns Harbor monitor ends 2026-04-01 (UTC). Yearly caches are 0.05 to 0.47 MB |
| EPA AirNow API (`AIRNOW_API_KEY`) | KEY UNSET | Degrades with `is_valid=False`. A key may not help Burns Harbor: its fence-line monitor was absent from the 4 public AirNow hourly files sampled (16, 18, 20, 30 Dec) |
| EEA download service (EU SO2) | OK | Verified (E1a) to 2025-12-31, up-to-date (UTD) for 2026. Files are stamped UTC+1 and are converted |
| EEA station metadata CSV | BLOCKED (HTTP 403) | Station coordinates came from a Zenodo copy of EEA data (record 14513586, CC BY 4.0), matched by yearly SO2 averages (about 0.01 ug/m3 apart) |
| NASA FIRMS VIIRS (`NASA_FIRMS_MAP_KEY`) | KEY UNSET | Falls back to NASA's public 7-day files, so nights before 2026-12-24 are unobserved |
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
| `FCX_ATLANTIC_HUELVA` | `2022-04-01..2022-06-30` | 12 of 19 (0 hot) | 220 | **SO2 yes, optical no.** SO2 excess 1.75 to 0.50 ug/m3 | Enclosed roof: 0 of 11 passes hot even before the outage |
| `FCX_GRESIK_PT_SMELTING` | `2023-05-01..2023-07-31` | 20 of 36 (0 hot) | N/A | **Blind.** 0 of 35 passes hot after restart too | No open SO2 feed. Equity `0.1926 -> 0.3218` is unit-tested; the switch falls outside this window |

SO2 excess = median over days of (downwind median minus upwind background, trailing 7 days).

### 2.1 Gijon (Verina) BF-B: readings
- **Coordinate corrected (2026-12-31).** `SPEC.md` and `config/a1_ground_truth_events.yaml` now use `43.52463, -5.73583`, Gijon (Verina). `PLAN.md` line 111 still lists the old point.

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

- The 25 Dec heat is one large patch **between** furnaces C and D (137 m apart). It cannot be assigned to C, so the 2026Q4 estimate (`0.45 / 0.82 / 1.00`) must **not** be read as "C is running".
- VIIRS saw 60 night detections on 25, 28 and 30 Dec (up to 9.87 MW). Its 375 m pixels cover both furnaces, so they are logged, not used.
- SO2: 0 hours. The archive ends 2026-04-01 and the live key is unset.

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

### 4.3 Sign-off (2026-12-31)
| Check | Result |
| :--- | :--- |
| Full gate, three engines | 105 passed; 100% of 494 statements (`geometry` 68, `pyrosmelt.engine` 247, `aeroport_sar.engine` 179) |
| Atlas rows | 50 in, 50 out: 45 / 2 / 3 |
| Benchmarks | 8 of 8 sites run; Gijon and Burns Harbor in sections 2.1 and 2.2 |
| Optional keys unset | `AIRNOW_API_KEY`, `NASA_FIRMS_MAP_KEY`: both fall back and are logged |
| SO2 monitor within 10 km | 17 of 50 plants |

## 5. Implementation Decisions Where the Spec Was Silent, Ambiguous or Not Achievable
| # | Topic | What was done | Evidence |
| :---: | :--- | :--- | :--- |
| 1 | Optical score | The same pixel must pass both TAI and B12, and the B12 ramp starts at 0.20. PLAN thresholds 0.08 / 0.32 / 0.35 are unchanged | Known-off passes scored "running" fell from 15 of 26 to 2 of 26 (Gijon, Cleveland, Dearborn). True hits fell from 0.965 to 0.895. Tuned on these same sites, so expect worse elsewhere |
| 2 | Desert false alarms | **Fixed in P0.5** with the slope and contrast gates | Section 2.3 |
| 3 | Tier 1 cut | TAI P90 >= 0.60, B12 P90 >= 0.35 and, since P0.5, gated heat P90 >= 0.50, at least 6 clear passes | Running benchmark sites reach 0.93+, idle Dearborn 0.48, Hayden 0.46 |
| 4 | `<250 KB` per pass | Enforced on decoded pixels. The network cost is about 2 MB per clear pass | Smallest readable blocks: B11 1,386 KB, B8A 286 KB, B12 271 KB, SCL 4 KB |
| 5 | `-0.1` offset | Not subtracted: Earth Search has already applied it, although its metadata still lists the offset | Open lake water reads 0.003 as delivered, and would read -0.097 if subtracted again |
| 6 | VIIRS | Not used where a second furnace shares the pixel (Gijon, Burns Harbor, Cleveland) | 375 m pixels against 137 m spacing at Burns Harbor |
| 7 | SO2 score | Excess divided by the site's own known-running excess; switched off below 1.0 (ppb or ug/m3) | Usable at Hayden and Huelva only |
| 8 | Late-published SO2 | Used for history, flagged `pit_safe: false` | EPA archive and verified EEA files appear months later |
| 9 | Cloud gaps | **Changed in P0.5:** the middle estimate holds its last value and only the range widens. `PLAN.md` line 108 still shows the old drift. The start value moved from 0.80 to a neutral 0.50 (my choice) | A single hot pass now persists until the next clear one: Gijon 2026Q1 mid is 0.52 because of one hot pass on 2025-12-28 |
| 10 | Satellite timing | Knowledge time = pass + 6 h | Matches a sampled scene (6.2 h) |
| 11 | `a2_aprons.yaml` | Outlines drawn on USDA NAIP photos (Moses Lake, Everett, Tesla) and Sentinel-2 (Zeebrugge); Renton from OpenStreetMap | Looks per site in section 4 |
| 12 | Zeebrugge position | Moved from the approximate `51.34, 3.21` to the ICO car terminal | OpenStreetMap area named "ICO" |
| 13 | Dry gate | Also requires zero snow on the ground, not only no snowfall | Lying snow changes radar brightness |
| 14 | Z-score start | Given only after 12 earlier dry passes on the same orbit | My choice, in `engine_params.yaml` |
| 15 | Radar satellites | Sentinel-1A, B, C and D are pooled within an orbit | Small calibration differences between satellites are not corrected |
| 16 | Shared HTTP helper | Moved to `orbital_core/http_client.py` | A2 must not import from A1 |
