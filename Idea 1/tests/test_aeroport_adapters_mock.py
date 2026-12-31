"""A2 adapters against fake servers. No network."""
import gzip
import io
import logging
import re
import tarfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pytest
import rasterio
import yaml
from pyproj import Transformer
from rasterio.transform import from_origin

from aeroport_sar.adapters import adsb_lol
from aeroport_sar.adapters.adsb_lol import AdsbLolAdapter
from aeroport_sar.adapters.open_meteo_era5 import OpenMeteoEra5Adapter
from aeroport_sar.adapters.sentinel1_rtc import Sentinel1RtcAdapter
from orbital_core.http_client import make_client

CONFIG = yaml.safe_load(Path("config/engine_params.yaml").read_text(encoding="utf-8"))["a2"]
SITES = yaml.safe_load(Path("config/a2_aprons.yaml").read_text(encoding="utf-8"))["sites"]
HUBS = [s for s in SITES if s["adsb_flow"]]
UTC = timezone.utc


def client(handler):
    return make_client(httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr("asyncio.sleep", instant)


# ---- adsb.lol ---------------------------------------------------------------
def position_file(when, aircraft):
    """A readsb half-hour file: index, time marker, callsign and position records, then a second slice."""
    ms = int(when.timestamp() * 1000)
    rows = [(5, 0, 0, 0, 0), (adsb_lol.MARKER, ms >> 32, np.int64(ms & 0xFFFFFFFF).astype("int32"), 10000, 0)]
    out = np.array(rows, adsb_lol.RECORD).tobytes()
    for hex_, sign, lat, lon, alt in aircraft:
        out += np.array([hex_, adsb_lol.IS_CALLSIGN + 1200], "<i4").tobytes() + sign.ljust(8).encode()
        out += np.array([(hex_, int(lat * 1e6), int(lon * 1e6), alt, 0)], adsb_lol.RECORD).tobytes()
    later = np.array([(adsb_lol.MARKER, ms >> 32, 0, 10000, 0), (0xDDDDDD, 1, 1, 1, 1)], adsb_lol.RECORD).tobytes()
    return gzip.compress(out + later)


def archive(day, front=True, slots=range(48)):
    aircraft = [(0xA00001, "BOE101", 47.4931, -122.2160, -123), (0xA00002, "DAL55", 40.0, -100.0, 1200),
                (0xA00003, "THY6", 47.53, -122.3019, -123), (0xA00004, "ASA7", 47.53, -122.3019, 80)]
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        positions = [(f"./heatmap/{s:02d}.bin.ttf", position_file(datetime(day.year, day.month, day.day, s // 2, 30 * (s % 2), tzinfo=UTC), aircraft))
                     for s in slots]
        traces = [(f"./traces/{i:02x}/trace_full_{i:06x}.json", bytes(20_000)) for i in range(60)]
        add("./README.txt", b"hello")
        for name, data in (positions + traces if front else traces + positions):
            add(name, data)
    return blob.getvalue()


def ranged(data, split=None, tag="prod-0", seen=None):
    """A GitHub-like server that honours Range, optionally with the tar cut into .aa and .ab."""
    parts = {".tar": data} if split is None else {".tar.aa": data[:split], ".tar.ab": data[split:]}

    def handler(request):
        url = str(request.url)
        body = next((d for s, d in parts.items() if url.endswith(s) and f"-{tag}.tar" in url), None)
        if body is None:
            return httpx.Response(404)
        a, b = map(int, re.match(r"bytes=(\d+)-(\d+)", request.headers["range"]).groups())
        if seen is not None:
            seen.append(b - a + 1)
        chunk = body[a : b + 1]
        return httpx.Response(206, content=chunk, headers={"content-range": f"bytes {a}-{a + len(chunk) - 1}/{len(body)}"})

    return handler


async def test_dates_before_the_archive_are_never_requested():
    def refuse(request):
        raise AssertionError("no request allowed")

    async with client(refuse) as c:
        got = await AdsbLolAdapter(c, CONFIG["adsb"], HUBS).fetch_day(date(2023, 11, 18))
    assert not got.available and got.payload_bytes == 0 and "before_archive_start" in got.warnings[0]


@pytest.mark.parametrize("front,split,tag", [(True, None, "prod-0"), (False, 700_000, "prod-0"), (True, 9_000, "prod-0tmp")])
async def test_day_is_read_in_small_slices(tmp_path, front, split, tag):
    day, sizes = date(2024, 6, 12), []
    async with client(ranged(archive(day, front), split, tag, sizes)) as c:
        adapter = AdsbLolAdapter(c, CONFIG["adsb"], HUBS, tmp_path)
        got = await adapter.fetch_day(day)
        calls = len(sizes)
        again = await adapter.fetch_day(day)
    assert got.available and got.warnings == [] and got.snapshots_read == 32
    # Dropped: the distant airliner, and a Seattle arrival passing 2,000 ft above Boeing Field.
    assert set(got.rows.hex) == {0xA00001, 0xA00003}
    boeing = got.rows[got.rows.hex == 0xA00001].iloc[0]
    assert boeing.callsign == "BOE101" and boeing.on_ground and boeing.time_utc == datetime(2024, 6, 12, 0, 0, tzinfo=UTC)
    assert got.payload_bytes <= 25_000_000 and len(sizes) == calls  # second call came from the cache
    assert again.rows.equals(got.rows) and again.payload_bytes == got.payload_bytes


async def test_payload_cap_stops_the_day():
    day = date(2024, 6, 12)
    async with client(ranged(archive(day))) as c:
        got = await AdsbLolAdapter(c, {**CONFIG["adsb"], "max_payload_mb": 0.02}, HUBS).fetch_day(day)
    assert not got.available and "PayloadCapExceeded" in got.warnings[0] and got.payload_bytes <= 20_000


async def test_whole_file_replies_are_refused_unread():
    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("the body must never be read")
            yield b""

    async with client(lambda r: httpx.Response(200, stream=Endless())) as c:
        got = await AdsbLolAdapter(c, CONFIG["adsb"], HUBS).fetch_day(date(2024, 6, 12))
    assert not got.available and "NotAPartialReply" in got.warnings[0]


async def test_missing_broken_and_partial_days():
    day = date(2024, 6, 12)
    async with client(lambda r: httpx.Response(404)) as c:
        assert (await AdsbLolAdapter(c, CONFIG["adsb"], HUBS).fetch_day(day)).warnings == ["archive_day_missing"]
    async with client(lambda r: httpx.Response(503)) as c:
        assert "adsb_read_failed" in (await AdsbLolAdapter(c, CONFIG["adsb"], HUBS).fetch_day(day)).warnings[0]
    async with client(ranged(archive(day, slots=range(0, 10)))) as c:
        got = await AdsbLolAdapter(c, CONFIG["adsb"], HUBS).fetch_day(day)
    assert got.available and got.warnings == ["partial_day: 10 of 32 snapshots"]
    async with client(ranged(archive(day, slots=[]))) as c:
        assert not (await AdsbLolAdapter(c, CONFIG["adsb"], HUBS).fetch_day(day)).available


async def test_aircraft_types_and_sample_days(tmp_path):
    table = gzip.compress(b"AC8427;N9050R;B38M;00;;;;\n0D11E9;XA-AMT;B38M;00;;;;\n000F22;X;C208;00;;;;\n")
    async with client(lambda r: httpx.Response(200, content=table)) as c:
        adapter = AdsbLolAdapter(c, CONFIG["adsb"], HUBS, tmp_path)
        assert await adapter.fetch_types({"B38M"}) == ({0xAC8427: "B38M", 0x0D11E9: "B38M"}, [])
    async with client(lambda r: httpx.Response(500)) as c:
        assert (await AdsbLolAdapter(c, CONFIG["adsb"], HUBS, tmp_path).fetch_types({"B38M"}))[1] == []  # cached
        bare = AdsbLolAdapter(c, CONFIG["adsb"], HUBS)
        assert "aircraft_types_failed" in (await bare.fetch_types({"B38M"}))[1][0]
    days = bare.sample_days(date(2024, 12, 31))
    assert days[0] == date(2023, 11, 19) and {d.weekday() for d in days} == set(range(7))


# ---- weather ----------------------------------------------------------------
async def test_weather_is_cached_and_failures_are_reported(tmp_path):
    hourly = {"time": ["2025-01-01T00:00", "2025-01-01T01:00"], "precipitation": [0.1, None], "snowfall": [0, 0], "snow_depth": [0, 0], "temperature_2m": [4, 4]}
    args = ("S", 47.0, -122.0, date(2025, 1, 1), date(2025, 1, 1))
    async with client(lambda r: httpx.Response(200, json={"hourly": hourly})) as c:
        hours, warnings = await OpenMeteoEra5Adapter(c, tmp_path).fetch(*args)
    assert warnings == [] and list(hours) == [datetime(2025, 1, 1, tzinfo=UTC)] and hours[datetime(2025, 1, 1, tzinfo=UTC)].precip_mm == 0.1
    async with client(lambda r: httpx.Response(500)) as c:
        assert (await OpenMeteoEra5Adapter(c, tmp_path).fetch(*args))[0] == hours
        assert (await OpenMeteoEra5Adapter(c).fetch(*args)) == ({}, ["weather_failed: HTTP 500"])


# ---- Sentinel-1 -------------------------------------------------------------
LON, LAT = -119.325, 47.1934
RING = [[LON - 0.004, LAT - 0.002], [LON + 0.004, LAT - 0.002], [LON + 0.004, LAT + 0.002], [LON - 0.004, LAT + 0.002]]


def radar_item(folder, name, when, value, orbit=100, covered=True):
    x, y = Transformer.from_crs(4326, 32611, always_xy=True).transform(LON, LAT)
    data = np.full((200, 200), value, dtype="float32")
    if not covered:
        data[:, 90:] = -32768
    path = folder / f"{name}.tif"
    with rasterio.open(path, "w", driver="GTiff", width=200, height=200, count=1, dtype="float32", crs="EPSG:32611",
                       transform=from_origin(x - 1000, y + 1000, 10, 10), nodata=-32768) as dst:
        dst.write(data, 1)
    return {"id": name, "assets": {"vv": {"href": str(path)}},
            "properties": {"datetime": when, "platform": "sentinel-1a", "sat:orbit_state": "descending", "sat:relative_orbit": 115, "sat:absolute_orbit": orbit}}


async def test_sentinel1_picks_the_full_slice_and_caches(tmp_path):
    items = [radar_item(tmp_path, "cut", "2025-01-01T14:20:00Z", 0.5, covered=False), radar_item(tmp_path, "full", "2025-01-01T14:20:25Z", 0.2),
             radar_item(tmp_path, "next", "2025-01-13T14:20:00Z", 0.3, orbit=101)]
    asked = []

    def handler(request):
        asked.append(request.content)
        if b'"token"' in request.content:
            return httpx.Response(200, json={"features": items[2:], "links": []})
        return httpx.Response(200, json={"features": items[:2], "links": [{"rel": "next", "body": {"token": "p2"}}]})

    async with client(handler) as c:
        adapter = Sentinel1RtcAdapter(c, CONFIG["sar"], tmp_path / "cache", sign=lambda href: href)
        got, warnings = await adapter.fetch("S", [RING], date(2015, 1, 1), date(2025, 2, 1))
        assert (await adapter.fetch("S", [RING], date(2015, 1, 1), date(2025, 2, 1)))[0] == got and len(asked) == 2
    assert warnings == [] and b"2017-01-01" in asked[0]  # never earlier than the archive start
    assert [r.item_id for r in got] == ["full", "next"] and got[0].gamma0_vv_linear == pytest.approx(0.2)
    assert got[0].valid_share == 1.0 and got[0].enl > 600 and got[0].knowledge_time_utc - got[0].event_time_utc == timedelta(hours=24)


async def test_sentinel1_reports_small_aprons_and_failures_without_leaking_tokens(tmp_path, caplog):
    small = [[LON, LAT], [LON + 0.0015, LAT], [LON + 0.0015, LAT + 0.0015], [LON, LAT + 0.0015]]
    sliver = [[LON, LAT], [LON + 0.0003, LAT], [LON + 0.0003, LAT + 0.0003], [LON, LAT + 0.0003]]
    broken = radar_item(tmp_path, "x", "2025-01-01T14:20:00Z", 0.5)
    broken["assets"]["vv"]["href"] = str(tmp_path / "gone.tif")
    no_vv = radar_item(tmp_path, "y", "2025-01-13T14:20:00Z", 0.5, orbit=101) | {"assets": {}}
    window = (date(2025, 1, 1), date(2025, 2, 1))
    with caplog.at_level(logging.WARNING):
        async with client(lambda r: httpx.Response(200, json={"features": [broken, no_vv], "links": []})) as c:
            adapter = Sentinel1RtcAdapter(c, CONFIG["sar"], sign=lambda href: href + "?sig=SECRET")
            for ring in (small, sliver):
                got, warnings = await adapter.fetch("S", [ring], *window)
                assert got == [] and "apron_too_small_for_radar" in warnings[0]
            got, warnings = await adapter.fetch("S", [RING], *window)
    assert [r.is_valid for r in got] == [False, False] and warnings == ["radar_reads_failed: 1 of 2"]
    assert got[1].warnings == ["no_vv_pixels_over_apron"]
    assert "SECRET" not in caplog.text and "SECRET" not in str(got)
    async with client(lambda r: httpx.Response(500)) as c:
        assert (await Sentinel1RtcAdapter(c, CONFIG["sar"]).fetch("S", [RING], *window)) == ([], ["stac_search_failed: HTTP 500"])
