"""Every adapter, offline: httpx.MockTransport, in-memory GeoTIFFs and synthetic CSV/Parquet."""
import asyncio
import io
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest
import rasterio
import yaml
from pyproj import Transformer
from rasterio.transform import from_origin

from pyrosmelt.adapters import _http
from pyrosmelt.adapters import savant_benchmark as savant
from pyrosmelt.adapters.airnow_live import AirNowLiveAdapter
from pyrosmelt.adapters.eea_so2 import EeaSo2Adapter
from pyrosmelt.adapters.epa_aqs_so2 import EpaAqsSo2Adapter
from pyrosmelt.adapters.nasa_firms import NasaFirmsAdapter
from pyrosmelt.adapters.noaa_asos_wind import NoaaAsosWindAdapter
from pyrosmelt.adapters.savant_benchmark import SavantBenchmarkAdapter
from pyrosmelt.adapters.sentinel2_swir import Sentinel2SwirAdapter
from pyrosmelt.adapters.statutory_events import StatutoryEventsAdapter
from pyrosmelt.engine import EngineParams, run_daily_series

CONFIG = yaml.safe_load(Path("config/engine_params.yaml").read_text(encoding="utf-8"))
PARAMS = EngineParams(**CONFIG)
LAT, LON = 41.63, -87.145
UTC = timezone.utc


def client(handler):
    return _http.make_client(httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr("asyncio.sleep", instant)


# ---- shared HTTP helper ----------------------------------------------------
async def test_retry_then_success_and_final_failure():
    calls = []

    def flaky(request):
        calls.append(1)
        return httpx.Response(503 if len(calls) < 3 else 200, text="ok")

    async with client(flaky) as c:
        assert (await _http.request(c, "GET", "https://x")).text == "ok"
    async with client(lambda r: httpx.Response(429)) as c:
        with pytest.raises(httpx.HTTPStatusError):
            await _http.request(c, "GET", "https://x")

    def broken(request):
        raise httpx.ConnectError("https://secret-key-in-url")

    async with client(broken) as c:
        with pytest.raises(httpx.ConnectError) as err:
            await _http.request(c, "GET", "https://x")
    assert "secret" not in _http.describe_error(err.value)


# ---- Sentinel-2 ------------------------------------------------------------
def write_band(path, fill, dtype, hot=None):
    x, y = Transformer.from_crs(4326, 32616, always_xy=True).transform(LON, LAT)
    data = np.full((100, 100), fill, dtype=dtype)
    if hot is not None:
        data[49:51, 49:51] = hot
    with rasterio.open(path, "w", driver="GTiff", width=100, height=100, count=1, dtype=dtype, crs="EPSG:32616",
                       transform=from_origin(x - 1000, y + 1000, 20, 20), nodata=0) as dst:
        dst.write(data, 1)


def stac_item(folder, item_id, when, scl=5, hot=9000, applied=True, seq="0", partial=False):
    folder = folder / item_id
    folder.mkdir()
    write_band(folder / "scl.tif", 0 if partial else scl, "uint8", hot=9)  # furnace itself looks "cloudy"
    write_band(folder / "b12.tif", 1500, "uint16", hot=hot)
    write_band(folder / "b11.tif", 1500, "uint16", hot=3000)
    write_band(folder / "b8a.tif", 1500, "uint16", hot=1500)
    names = {"scl": "scl", "swir22": "b12", "swir16": "b11", "nir08": "b8a"}
    return {
        "id": item_id,
        "properties": {"datetime": when, "s2:processing_baseline": "05.13", "s2:sequence": seq,
                       "earthsearch:boa_offset_applied": applied},
        "assets": {k: {"href": str(folder / f"{v}.tif")} for k, v in names.items()},
    }


async def test_sentinel2_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITAL_RAW_CACHE", str(tmp_path / "raw"))
    items = [
        stac_item(tmp_path, "S2A_T1_20261212", "2026-12-12T16:51:57Z"),
        stac_item(tmp_path, "S2B_T1_20261215", "2026-12-15T16:51:57Z", scl=9),  # cloudy ring
        stac_item(tmp_path, "S2C_T1_20261220", "2026-12-20T16:51:57Z", partial=True, seq="1"),
        stac_item(tmp_path, "S2C_T2_20261220", "2026-12-20T16:52:10Z", applied=False),  # neighbour tile is complete
        stac_item(tmp_path, "S2C_T1_20261230", "2026-12-30T16:51:57Z", partial=True),
    ]
    broken = stac_item(tmp_path, "S2A_T1_20261222", "2026-12-22T16:51:57Z")
    broken["assets"]["swir22"]["href"] = str(tmp_path / "missing.tif")
    items.append(broken)

    def handler(request):  # two pages
        if b'"next"' in request.content:
            return httpx.Response(200, json={"features": items[3:], "links": []})
        link = {"rel": "next", "href": "https://stac/search", "body": {"next": "p2"}}
        return httpx.Response(200, json={"features": items[:3], "links": [link]})

    async with client(handler) as c:
        passes, warnings = await Sentinel2SwirAdapter(c, PARAMS, CONFIG["sentinel2"]).fetch(
            "X", LAT, LON, 100.0, date(2026, 12, 1), date(2026, 12, 30))
    assert warnings == [] and [p.event_time_utc.day for p in passes] == [12, 15, 20, 22, 30]
    hot, cloudy, merged, missing_band, nodata = passes
    assert hot.is_clear and hot.tai_max == pytest.approx((0.9 - 0.15) / (0.9 + 0.15))
    assert hot.hot_pixel_count >= 1 and hot.knowledge_time_utc.hour == 22
    assert not cloudy.is_clear and cloudy.is_valid and cloudy.tai_max is None
    # Offset not applied upstream: 0.1 is subtracted here, exactly once.
    assert merged.item_id == "S2C_T2_20261220" and merged.tai_max == pytest.approx((0.8 - 0.05) / (0.8 + 0.05))
    assert not missing_band.is_valid and missing_band.warnings
    assert not nodata.is_valid and not nodata.is_clear
    assert len(list((tmp_path / "raw").glob("*.npz"))) == 2


async def test_sentinel2_square_core_sees_only_its_own_box(tmp_path):
    item = stac_item(tmp_path, "S2A_T1_20261212", "2026-12-12T16:51:57Z")
    async with client(lambda r: httpx.Response(200, json={"features": [item], "links": []})) as c:
        adapter = Sentinel2SwirAdapter(c, PARAMS, CONFIG["sentinel2"])
        window = (date(2026, 12, 1), date(2026, 12, 13))
        on_target, _ = await adapter.fetch("X", LAT, LON, 60.0, *window, shape="square")
        beside, _ = await adapter.fetch("X", LAT + 0.0009, LON, 60.0, *window, shape="square")  # 100 m north
    assert on_target[0].hot_pixel_count >= 1 and beside[0].is_clear and beside[0].hot_pixel_count == 0


async def test_sentinel2_search_failure_is_reported_not_raised():
    async with client(lambda r: httpx.Response(500)) as c:
        passes, warnings = await Sentinel2SwirAdapter(c, PARAMS, CONFIG["sentinel2"]).fetch(
            "X", LAT, LON, 100.0, date(2026, 12, 1), date(2026, 12, 2))
    assert passes == [] and warnings == ["stac_search_failed: HTTP 500"]


# ---- FIRMS -----------------------------------------------------------------
FIRMS = """latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight
41.6305,-87.1451,330,0.4,0.4,2026-12-28,0729,N20,nominal,2.0NRT,290,3.2,N
41.6305,-87.1451,330,0.4,0.4,2026-12-28,1830,N20,nominal,2.0NRT,290,9.9,D
41.7000,-87.1451,330,0.4,0.4,2026-12-28,0729,N20,nominal,2.0NRT,290,5.0,N
"""


AREAS = {"USA": {"country": "United_States", "box": [-111, 32, -81, 42]}}
TODAY = date(2026, 12, 31)
COVERAGE = "data_id,min_date,max_date\nVIIRS_NOAA20_SP,2018-04-01,2026-09-30\nVIIRS_NOAA20_NRT,2026-10-01,2026-12-31\n"


def fire_adapter(c, tmp_path):
    return NasaFirmsAdapter(c, 1.5, tmp_path, AREAS, TODAY)


async def test_firms_keyless_covers_last_week_only(monkeypatch, tmp_path):
    monkeypatch.delenv("NASA_FIRMS_MAP_KEY", raising=False)
    async with client(lambda r: httpx.Response(200, text=FIRMS) if "noaa-20" in str(r.url) else httpx.Response(404)) as c:
        found, warnings = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, date(2026, 12, 1), date(2026, 12, 30), "USA")
        early, _ = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, date(2026, 5, 1), date(2026, 5, 9), "USA")
    assert [f.frp_mw for f in found] == [3.2] and early == []  # daytime and distant fires dropped
    assert "unset" in warnings[0] and warnings[1:] == ["firms_request_failed: HTTP 404"]


async def test_firms_finished_years_need_no_key_and_are_downloaded_once(monkeypatch, tmp_path):
    monkeypatch.delenv("NASA_FIRMS_MAP_KEY", raising=False)
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, text=FIRMS.replace("2026-12-28", "2025-03-04"))

    async with client(handler) as c:
        adapter, window = fire_adapter(c, tmp_path), (date(2025, 1, 1), date(2025, 12, 31), "USA")
        (found, warnings), _ = await asyncio.gather(adapter.fetch("X", LAT, LON, *window), adapter.fetch("Y", LAT, LON, *window))
        again, _ = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, *window)  # a new run reads the disk
    assert len(urls) == 2 and all("viirs-" in u and "2025_United_States" in u for u in urls)
    assert len(found) == len(again) == 1 and warnings == []  # both files hold the same fire


async def test_firms_key_asks_the_archive_that_holds_the_day(monkeypatch, tmp_path):
    monkeypatch.setenv("NASA_FIRMS_MAP_KEY", "SECRET")
    urls = []

    def handler(request):
        urls.append(str(request.url))
        table = FIRMS if urls[-1].endswith("2026-12-26") else FIRMS.splitlines()[0]
        return httpx.Response(200, text=COVERAGE if "availability" in urls[-1] else table)

    async with client(handler) as c:
        found, warnings = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, date(2026, 9, 20), date(2026, 12, 30), "USA")
    area = [u for u in urls if "/area/" in u]
    assert len(area) == 6 + 7 + 6 + 7 and all(("_SP" in u) == ("2026-09" in u) for u in area)
    assert all(u.count("-111,32,-81,42") == 1 and int(u.split("/")[-2]) <= 5 for u in area)
    assert len(found) == 1 and warnings == []
    assert {p.name for p in tmp_path.iterdir()} == {f"firms_USA_2026_{m}.parquet" for m in ("09", "10", "11")}  # December is still open


async def test_firms_uses_the_keyed_archive_until_last_years_files_are_out(monkeypatch, tmp_path):
    """On 1 January NASA has no yearly file for the year that just ended. Its days must not turn into silence."""
    urls = []

    def handler(request):
        urls.append(url := str(request.url))
        if "data/country" in url:
            return httpx.Response(404)
        if "availability" in url:
            return httpx.Response(200, text=COVERAGE.replace("2026-12-31", "2027-01-01"))
        two_satellites = FIRMS + FIRMS.splitlines()[1].replace("N20", "N21")
        return httpx.Response(200, text=two_satellites if url.endswith("2026-12-26") else FIRMS.splitlines()[0])

    window = (date(2026, 11, 1), date(2026, 12, 31), "USA")
    async with client(handler) as c:
        monkeypatch.setenv("NASA_FIRMS_MAP_KEY", "SECRET")
        adapter = NasaFirmsAdapter(c, 1.5, tmp_path, AREAS, date(2027, 1, 1))
        found, warnings = await adapter.fetch("X", LAT, LON, *window)
        asked = len(urls)
        nights = await adapter.satellites_by_night(*window)
        monkeypatch.delenv("NASA_FIRMS_MAP_KEY")
        keyless = NasaFirmsAdapter(c, 1.5, tmp_path / "other", AREAS, date(2027, 1, 1))
        nothing, complaint = await keyless.fetch("X", LAT, LON, *window)
        no_nights = await keyless.satellites_by_night(*window)
    assert len(found) == 2 and warnings == [] and nights == {date(2026, 12, 28): 2}
    assert len(urls) == asked + 2  # the night count asks for nothing new; the keyless run tries the two yearly files
    assert nothing == [] and complaint == ["firms_request_failed: HTTP 404"] and no_nights == {}  # no data, so nothing to call silent


async def test_firms_never_logs_the_key(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("NASA_FIRMS_MAP_KEY", "SECRET")
    window = (date(2026, 12, 1), date(2026, 12, 12), "USA")
    with caplog.at_level("INFO"):
        async with client(lambda r: httpx.Response(200, text="Invalid MAP_KEY.")) as c:
            _, invalid = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, *window)
        async with client(lambda r: httpx.Response(200, text=COVERAGE) if "availability" in str(r.url) else httpx.Response(200, text="Exceeded")) as c:
            found, refused = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, *window)
        async with client(lambda r: httpx.Response(403)) as c:
            _, blocked = await fire_adapter(c, tmp_path).fetch("X", LAT, LON, *window)
    assert found == [] and list(tmp_path.iterdir()) == []  # a failed month is not kept
    assert "is the key valid" in invalid[0] and "not a fire table" in refused[0] and blocked == ["firms_request_failed: HTTP 403"]
    assert "SECRET" not in caplog.text and not any("SECRET" in w for w in invalid + refused + blocked)


# ---- EPA AQS ---------------------------------------------------------------
def aqs_zip():
    head = ("State Code,County Code,Site Num,Parameter Code,POC,Date GMT,Time GMT,Sample Measurement,"
            "Units of Measure,Date of Last Change\n")
    rows = [
        "18,127,0028,42401,1,2025-07-01,12:00,4.0,Parts per billion,2025-11-01",
        "18,127,0028,42401,2,2025-07-01,12:00,6.0,Parts per billion,2025-11-01",
        "17,031,0001,42401,1,2025-07-01,12:00,99.0,Parts per billion,2025-11-01",
    ]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("hourly_42401_2025.csv", head + "\n".join(rows))
    return buffer.getvalue()


async def test_epa_archive_is_filtered_cached_and_flagged(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=aqs_zip()) if "2025" in str(request.url) else httpx.Response(404)

    async with client(handler) as c:
        adapter = EpaAqsSo2Adapter(c, tmp_path, ["18-127"])
        hours, warnings = await adapter.fetch("X", "18-127-0028", date(2025, 7, 1), date(2025, 7, 2))
        again, _ = await adapter.fetch("X", "18-127-0028", date(2025, 7, 1), date(2025, 7, 2))
        none, gap = await adapter.fetch("X", "18-127-0028", date(2025, 12, 1), date(2025, 12, 30))
        missing, failed = await adapter.fetch("X", "18-127-0028", date(2026, 1, 1), date(2026, 1, 2))
    assert len(calls) == 2 and warnings == [] and len(again) == 1
    assert hours[0].value == 5.0 and hours[0].is_archival_lagged  # two instruments averaged
    assert hours[0].knowledge_time_utc.date() == date(2025, 11, 1)
    cached = pd.read_parquet(tmp_path / "epa_aqs_so2_2025.parquet")
    assert set(cached.station_id) == {"18-127-0028"}
    assert none == [] and "archive ends 2025-07-01" in gap[0]
    assert missing == [] and "HTTP 404" in failed[0]


# ---- AirNow ----------------------------------------------------------------
async def test_airnow_without_key_degrades(monkeypatch):
    monkeypatch.delenv("AIRNOW_API_KEY", raising=False)
    async with client(lambda r: pytest.fail("must not call the network")) as c:
        hours, valid, warnings = await AirNowLiveAdapter(c).fetch("X", LAT, LON, date(2026, 12, 1), date(2026, 12, 30))
    assert hours == [] and not valid and "AIRNOW_API_KEY unset" in warnings[0]


async def test_airnow_with_key(monkeypatch):
    monkeypatch.setenv("AIRNOW_API_KEY", "SECRET")
    row = {"UTC": "2026-12-18T18:00", "Value": 1.6, "Unit": "PPB", "FullAQSCode": "180890034"}
    replies = [httpx.Response(200, json=[row, {**row, "Value": -999.0}]), httpx.Response(200, json=[]), httpx.Response(401)]
    async with client(lambda r: replies.pop(0)) as c:
        adapter, args = AirNowLiveAdapter(c), ("X", LAT, LON, date(2026, 12, 18), date(2026, 12, 18))
        hours, valid, _ = await adapter.fetch(*args)
        assert valid and [h.value for h in hours] == [1.6] and hours[0].unit == "ppb"
        _, valid, warnings = await adapter.fetch(*args)
        assert not valid and warnings == ["airnow_no_so2_monitor_reporting_nearby"]
        _, valid, warnings = await adapter.fetch(*args)
        assert not valid and warnings == ["airnow_request_failed: HTTP 401"]


# ---- EEA -------------------------------------------------------------------
def eea_file(rows):
    table = pd.DataFrame(rows, columns=["Start", "Value", "Validity", "ResultTime"])
    table["Start"], table["ResultTime"] = pd.to_datetime(table["Start"]), pd.to_datetime(table["ResultTime"])
    table["Unit"] = "ug.m-3"
    buffer = io.BytesIO()
    table.to_parquet(buffer)
    return buffer.getvalue()


async def test_eea_merges_verified_over_recent_and_fixes_the_clock(tmp_path):
    recent = eea_file([("2026-01-01 01:00", 2.0, 1, "2026-01-02 02:36"), ("2026-01-01 02:00", 3.0, -1, "2026-01-02 02:36"),
                       ("2026-01-01 03:00", 4.0, 1, "2026-01-02 02:36")])
    verified = eea_file([("2026-01-01 01:00", 7.0, 1, "2026-09-02 18:00")])

    def handler(request):
        if request.method == "POST":
            folder = "utd" if b'"dataset":1' in request.content.replace(b" ", b"") else "e1a"
            return httpx.Response(200, text=f"ParquetFileUrl\r\nhttps://blob/{folder}/SP_1.parquet\r\n")
        return httpx.Response(200, content=recent if "utd" in str(request.url) else verified)

    async with client(handler) as c:
        adapter = EeaSo2Adapter(c, tmp_path, 1, 3)
        for _ in range(2):  # second round comes from the cache
            hours, warnings = await adapter.fetch("X", "ES", "SP_1", date(2026, 1, 1), date(2026, 1, 1))
    assert warnings == [] and [h.value for h in hours] == [7.0, 4.0]  # invalid hour dropped
    assert hours[0].event_time_utc == datetime(2026, 1, 1, 0, tzinfo=UTC)  # UTC+1 stamp converted
    assert hours[0].is_archival_lagged and hours[0].knowledge_time_utc.month == 9
    assert not hours[1].is_archival_lagged and hours[1].knowledge_time_utc == datetime(2026, 1, 1, 6, tzinfo=UTC)


async def test_eea_missing_file_and_outage(tmp_path):
    replies = [httpx.Response(200, text="ParquetFileUrl"), httpx.Response(404)]
    async with client(lambda r: replies.pop(0)) as c:
        hours, warnings = await EeaSo2Adapter(c, tmp_path, 1, 3).fetch("X", "ES", "SP_1", date(2026, 1, 1), date(2026, 1, 1))
    assert hours == [] and warnings == ["eea_utd_no_file_for_SP_1", "eea_e1a_failed: HTTP 404"]


# ---- wind ------------------------------------------------------------------
ASOS = "station,valid,sknt,drct\nGYY,2026-12-17 02:10,10.00,350.00\nGYY,2026-12-17 02:50,10.00,10.00\nGYY,2026-12-17 03:50,5.00,M\n"
ERA5 = {"hourly": {"time": ["2026-12-17T02:00", "2026-12-17T03:00"], "wind_speed_10m": [3.0, None],
                   "wind_direction_10m": [90, None]}}


async def test_wind_vector_average_across_north(tmp_path):
    async with client(lambda r: httpx.Response(200, text=ASOS)) as c:
        adapter = NoaaAsosWindAdapter(c, tmp_path, CONFIG["wind"])
        for _ in range(2):
            winds, warnings = await adapter.fetch("X", LAT, LON, "GYY", date(2026, 12, 17), date(2026, 12, 17))
    (hour,) = winds.values()  # the hour with no direction is dropped
    assert warnings == [] and min(hour.wind_from_deg, 360 - hour.wind_from_deg) < 0.01  # north, not south
    assert hour.wind_speed_ms == pytest.approx(5.14444) and hour.station_id == "asos:GYY"


async def test_wind_falls_back_to_era5_then_to_nothing(tmp_path):
    def handler(request):
        if "mesonet" in str(request.url):
            return httpx.Response(200, text="station,valid,sknt,drct\n")
        return httpx.Response(200, json=ERA5)

    async with client(handler) as c:
        winds, warnings = await NoaaAsosWindAdapter(c, tmp_path, CONFIG["wind"]).fetch(
            "X", LAT, LON, "GYY", date(2026, 12, 17), date(2026, 12, 17))
    assert [w.station_id[:4] for w in winds.values()] == ["era5"] and "wind_asos_failed" in warnings[0]
    async with client(lambda r: httpx.Response(500)) as c:
        winds, warnings = await NoaaAsosWindAdapter(c, tmp_path / "b", CONFIG["wind"]).fetch(
            "X", LAT, LON, None, date(2026, 12, 17), date(2026, 12, 17))
    assert winds == {} and warnings == ["wind_era5_failed: HTTP 500"]


async def test_sentinel2_settled_windows_are_cached(tmp_path):
    item = stac_item(tmp_path, "S2A_T1_20261212", "2026-12-12T16:51:57Z")
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"features": [item], "links": []})

    window = (date(2026, 12, 1), date(2026, 12, 13))
    async with client(handler) as c:
        for today, expected_calls in ((date(2026, 12, 14), 1), (date(2026, 12, 31), 2), (date(2026, 12, 31), 2)):
            adapter = Sentinel2SwirAdapter(c, PARAMS, CONFIG["sentinel2"], tmp_path / "cache", today)
            passes, _ = await adapter.fetch("X", LAT, LON, 100.0, *window)
            assert len(calls) == expected_calls and passes[0].is_clear  # fresh windows are never cached


async def test_sentinel2_scene_kept_only_in_the_paid_archive_is_skipped_and_still_cached(tmp_path):
    item = stac_item(tmp_path, "S2A_T1_20261212", "2026-12-12T16:51:57Z")
    paid = stac_item(tmp_path, "S2B_T1_20261209", "2026-12-09T16:51:57Z")
    paid["assets"]["scl"]["href"] = "s3://sentinel-s2-l2a/SCL.jp2"
    async with client(lambda r: httpx.Response(200, json={"features": [paid, item], "links": []})) as c:
        adapter = Sentinel2SwirAdapter(c, PARAMS, CONFIG["sentinel2"], tmp_path / "cache", date(2026, 12, 31))
        passes, _ = await adapter.fetch("X", LAT, LON, 100.0, date(2026, 12, 1), date(2026, 12, 13))
    assert not passes[0].is_valid and passes[0].warnings == ["no_open_file: S2B_T1_20261209"]
    assert passes[1].is_clear and len(list((tmp_path / "cache").rglob("*.parquet"))) == 1


# ---- statutory notices ------------------------------------------------------
STATUTORY = yaml.safe_load(Path("config/a1_statutory_events.yaml").read_text(encoding="utf-8"))
MICHIGAN = {"Results": [
    {"Path": "/x/SearchData/2025/03/25/10/00/Cleveland-Cliffs-Dearborn-Works",
     "Html": "<div><h3>Cleveland-Cliffs Steel LLC</h3><ul><li><strong>Site address: </strong>4001 Miller Rd, Dearborn, MI</li>"
             "<li><strong>County:</strong> Wayne</li><li><strong>Type of company action:</strong> Layoff</li>"
             "<li><strong>Layoff date:</strong> 7/15/2025</li><li><strong>Number of jobs impacted:</strong> 1,600</li></ul></div>"},
    {"Path": "/x/SearchData/2025/10/29/12/34/Vista-Maria",
     "Html": '<div><a class="content-title-link" href="/n.pdf">Vista Maria</a></div><div><p><strong>City:</strong> Dearborn Heights<br />'
             "<strong>Layoff date:</strong> December 19, 2025<br /><strong>Number of jobs impacted:</strong> 154</p></div>"},
    {"Path": "/x/SearchData/2025/11/01/00/00/No-Title-Here", "Html": "<div>Layoff date: 13/45/2025</div>"},
    {"Path": "/x/About", "Html": "<h3>Not a notice</h3>"},
]}
INDIANA = """<table><tr><th>Company</th></tr>
<tr><td>ArcelorMittal USA, LLC dba ArcelorMittal Burns Harbor</td><td>Burns Harbor</td><td>715</td><td>4/13/2020</td><td>4/12/2020</td>
<td>331110</td><td>Iron and Steel Mills</td><td>LO</td><td></td></tr>
<tr><td>ArcelorMittal Burns Harbor Revised (4/21/20)</td><td>Burns Harbor</td><td>N/A</td><td>N/A</td><td>N/A</td><td>N/A</td><td>N/A</td><td>N/A</td><td></td></tr>
<tr><td>Dexter Axle</td><td>Elkhart</td><td>51</td><td>10/29/2026</td><td>No date</td><td>336350</td><td>Parts</td><td>CL</td><td></td></tr></table>"""


def breakdown_pdf(lines):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with plt.rc_context({"pdf.fonttype": 42}):
        fig = plt.figure()
        for i, line in enumerate(lines):
            fig.text(0.05, 0.9 - 0.1 * i, line)
        out = io.BytesIO()
        fig.savefig(out, format="pdf")
        plt.close(fig)
    return out.getvalue()


FORM = ["Company Name : US STEEL - EDGAR THOMSON PLANT", "Name of Person Reporting Breakdown : JANE DOE",
        "Nature of Breakdown : VESSEL F BOOMER", "Date and time of Breakdown : 02/23/2025 07:00:00 AM"]


def register(pdf):
    def handler(request):
        host = request.url.host
        if "michigan" in host:
            return httpx.Response(200, json=MICHIGAN)
        if "in.gov" in host:
            return httpx.Response(200, text=INDIANA)
        return httpx.Response(200, content=pdf) if "usrfiles" in host else httpx.Response(403)

    return handler


async def test_statutory_registers_are_read_and_matched():
    async with client(register(breakdown_pdf(FORM))) as c:
        notices, sources = await StatutoryEventsAdapter(c, STATUTORY).fetch_notices()
    by_company = {n.company: n for n in notices}
    cliffs = by_company["Cleveland-Cliffs Steel LLC"]
    assert (cliffs.site_id, cliffs.effective_date, cliffs.jobs_affected) == ("CLF_DEARBORN", date(2025, 7, 15), 1600)
    assert cliffs.event_time_utc == datetime(2025, 3, 25, tzinfo=UTC) and cliffs.details == "Layoff"
    maria = by_company["Vista Maria"]
    assert maria.site_id == "UNMATCHED" and maria.effective_date == date(2025, 12, 19)
    assert by_company["No Title Here"].effective_date is None
    burns = by_company["ArcelorMittal USA, LLC dba ArcelorMittal Burns Harbor"]
    assert burns.site_id == "CLF_BURNS_HARBOR" and burns.details == "Layoff" and by_company["Dexter Axle"].effective_date is None
    edgar = by_company["US STEEL - EDGAR THOMSON PLANT"]
    assert edgar.site_id == "USS_EDGAR_THOMSON" and edgar.event_time_utc == datetime(2025, 2, 23, 12, tzinfo=UTC)
    assert edgar.details == "VESSEL F BOOMER" and not any("JANE DOE" in n.model_dump_json() for n in notices)
    status = {s.source_id: (s.status, s.notices_read, s.notices_matched) for s in sources}
    assert status == {"MI_LEO_WARN": ("OK", 3, 1), "IN_DWD_WARN": ("OK", 2, 1), "PA_ACHD_BREAKDOWN_22951": ("OK", 1, 1),
                      "AZ_ADEQ_EXCESS_EMISSIONS": ("BLOCKED", 0, 0)}
    assert next(s.detail for s in sources if s.status == "BLOCKED") == "HTTP 403"


@pytest.mark.parametrize("pdf", [b"not a pdf", None])
async def test_unreadable_breakdown_form_is_blocked_not_guessed(pdf):
    async with client(register(pdf or breakdown_pdf(["Some other form"]))) as c:
        notices, sources = await StatutoryEventsAdapter(c, STATUTORY).fetch_notices()
    assert not any(n.notice_type == "EXCESS_EMISSION" for n in notices)
    assert {s.source_id for s in sources if s.status == "BLOCKED"} == {"PA_ACHD_BREAKDOWN_22951", "AZ_ADEQ_EXCESS_EMISSIONS"}


async def test_empty_register_and_reopened_site_are_reported():
    async with client(lambda r: httpx.Response(200, json={"Results": []})) as c:
        _, sources = await StatutoryEventsAdapter(c, STATUTORY).fetch_notices()
    detail = {s.source_id: s.detail for s in sources}
    assert detail["MI_LEO_WARN"] == "no rows" and "write a reader" in detail["AZ_ADEQ_EXCESS_EMISSIONS"]


async def test_only_reviewed_anchor_events_reach_the_filter():
    async with client(lambda r: httpx.Response(500)) as c:
        adapter = StatutoryEventsAdapter(c, STATUTORY)
        (anchor,) = adapter.anchors("CLF_DEARBORN_BF", date(2025, 1, 1), date(2025, 12, 31))
        assert anchor.event_time_utc == anchor.knowledge_time_utc == datetime(2025, 7, 15, tzinfo=UTC) and anchor.reading == 0.0
        assert adapter.anchors("CLF_DEARBORN_BF", date(2025, 8, 1), date(2025, 12, 31)) == []
        assert adapter.anchors("CLF_BURNS_HARBOR_BFC", date(2026, 1, 1), date(2026, 12, 31)) == []  # press only, not a filing


# ---- SAVANT ------------------------------------------------------------------
def savant_reference():
    row = dict(published=date(2025, 5, 1), global_basis="published", row_basis="published")
    return {
        "url_base": "https://savant.test/", "attribution": "SAVANT",
        "months": [
            {"month": "2025-01", "global": 0.1, "row": 0.099, "url": "jan", **row},
            {"month": "2025-02", "global": 0.137, "row": 0.2, "url": "feb", **row},
            {"month": "2025-12", "global": 0.15, "row": 0.3, "url": "down", **row},
            {"month": "2026-01", "global": None, "global_basis": None, "row": 0.14, "row_basis": "derived", "url": "x", "published": date(2026, 2, 9)},
        ],
        "named_plants": [
            {"plant_id": p, "month": "2025-01", "savant_state": "INACTIVE", "note": "n", "published": date(2025, 2, 9), "url": "jan"}
            for p in ("COLD", "HOT", "UNSEEN")
        ],
    }


async def test_savant_articles_are_checked_against_the_config():
    pages = {"/jan/": "inactive at <b>10%</b> and 9.9%", "/feb/": "rose to 13.75% then 20 %"}

    def handler(request):
        text = pages.get(request.url.path)
        return httpx.Response(200, text=text) if text else httpx.Response(404)

    async with client(handler) as c:
        got = await SavantBenchmarkAdapter(c, savant_reference()).confirm_published()
    assert got == {"2025-01": "CONFIRMED", "2025-02": "NOT_FOUND", "2025-12": "BLOCKED: HTTP 404", "2026-01": "DERIVED_ONLY"}


def test_savant_month_arithmetic():
    assert savant.month_end("2025-12") == datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC)
    daily = run_daily_series("P", date(2025, 1, 30), date(2025, 2, 2), [], [], {}, None, PARAMS, "t", "primary_copper_smelter")
    assert savant.monthly_means(daily) == {"2025-01": 0.5, "2025-02": 0.5}
    share = savant.inactive_share({"A": {"2025-01": 1.0, "2025-02": 0.5}, "B": {"2025-01": 0.0}}, {"A": 300.0, "B": 100.0, "C": 9.0})
    assert share == {"2025-01": 0.25}  # February is dropped because B has no estimate
    assert savant.inactive_share({}, {}) == {}
    got = savant.agreement({"a": 0.1, "b": 0.2, "c": 0.3}, {"a": 0.2, "b": 0.3, "c": 0.4, "d": 0.9, "e": None})
    assert got.months == 3 and got.correlation == pytest.approx(1.0) and got.mean_difference == pytest.approx(-0.1)
    assert savant.agreement({"a": 0.1}, {"a": 0.2}).correlation is None and savant.agreement({}, {"a": 0.2}).months == 0


def test_savant_crosscheck_rows():
    adapter = SavantBenchmarkAdapter(None, savant_reference())
    index = adapter.crosscheck_index({"2025-01": 0.3}, 2, {"2025-01": "CONFIRMED"}, "engine")
    assert index[0]["difference_to_row"] == pytest.approx(0.201) and index[1]["engine_inactive_share"] is None
    assert index[0]["knowledge_time_utc"] == datetime(2025, 5, 1, 23, 59, 59, tzinfo=UTC)
    assert index[0]["source_attribution"] == "engine; SAVANT" and index[0]["url"] == "https://savant.test/jan/"
    means = {"COLD": {"2025-01": 0.1}, "HOT": {"2025-01": 0.9}, "UNSEEN": {"2025-01": 0.1}}
    passes = {"COLD": {"2025-01": (4, 0)}, "HOT": {"2025-01": (4, 4)}, "UNSEEN": {"2025-01": (1, 0)}}
    named = adapter.crosscheck_plants(means, passes, 0.5, 2, "engine")
    assert [(r["engine_state"], r["agree"]) for r in named] == [("INACTIVE", True), ("ACTIVE", False), ("NO_VERDICT", None)]
