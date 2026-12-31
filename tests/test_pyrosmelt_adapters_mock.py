"""Every adapter, offline: httpx.MockTransport, in-memory GeoTIFFs and synthetic CSV/Parquet."""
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
from pyrosmelt.adapters.airnow_live import AirNowLiveAdapter
from pyrosmelt.adapters.eea_so2 import EeaSo2Adapter
from pyrosmelt.adapters.epa_aqs_so2 import EpaAqsSo2Adapter
from pyrosmelt.adapters.nasa_firms import NasaFirmsAdapter
from pyrosmelt.adapters.noaa_asos_wind import NoaaAsosWindAdapter
from pyrosmelt.adapters.sentinel2_swir import Sentinel2SwirAdapter
from pyrosmelt.engine import EngineParams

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


async def test_firms_keyless_covers_last_week_only(monkeypatch):
    monkeypatch.delenv("NASA_FIRMS_MAP_KEY", raising=False)
    async with client(lambda r: httpx.Response(200, text=FIRMS) if "noaa-20" in str(r.url) else httpx.Response(404)) as c:
        adapter = NasaFirmsAdapter(c, 1.5)
        found, warnings = await adapter.fetch("X", LAT, LON, date(2026, 12, 1), date(2026, 12, 30), "USA", date(2026, 12, 31))
        old, _ = await adapter.fetch("X", LAT, LON, date(2025, 1, 1), date(2025, 2, 1), "USA", date(2026, 12, 31))
    assert [f.frp_mw for f in found] == [3.2] and old == []  # daytime and distant fires dropped
    assert "unset" in warnings[0] and sum("404" in w for w in warnings) == 2


async def test_firms_keyed_requests_never_log_the_key(monkeypatch):
    monkeypatch.setenv("NASA_FIRMS_MAP_KEY", "SECRET")
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, text="Invalid MAP_KEY.") if len(urls) == 1 else httpx.Response(403)

    async with client(handler) as c:
        found, warnings = await NasaFirmsAdapter(c, 1.5).fetch(
            "X", LAT, LON, date(2026, 12, 1), date(2026, 12, 12), None, date(2026, 12, 31))
    assert found == [] and len(urls) == 9 and all("SECRET" in u for u in urls)
    assert warnings and not any("SECRET" in w for w in warnings)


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
