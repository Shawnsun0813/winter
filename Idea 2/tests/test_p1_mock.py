"""Offline tests for the optional P1 layer and the chart: synthetic rasters and canned replies only."""

import json
from datetime import date, timedelta

import httpx
import numpy as np
import pandas as pd
import pytest
import rasterio
import shapely
from PIL import Image
from pyproj import Transformer
from rasterio.transform import from_origin

from reit_sno import p1, plots
from reit_sno.adapters import albedo_check as ac
from reit_sno.adapters import weather_hail as wh
from reit_sno.adapters.http import PoliteClient

ALBEDO = ac.AlbedoConfig(
    min_box_sqft=25000, stac_search_url="https://stac.test/search", collection="s2",
    assets={"blue": "B02", "green": "B03", "red": "B04", "nir": "B08", "scl": "SCL"}, max_scene_cloud_pct=60,
    coefficients={"blue": 0.356, "green": 0.141, "red": 0.130, "nir": 0.373}, dark_max=0.25, white_min=0.55,
    sustained_passes=3, min_temp_c=3, erosion_m=10, clear_scl=[4, 5], min_clear_share=0.8,
)
WEATHER = wh.WeatherConfig(window_days=10, heavy_rain_mm=15, freeze_tmax_c=0, station_search_deg=0.3, min_coverage=0.9,
                           station_list_url="https://noaa.test/list", daily_url="https://noaa.test/daily")
HAIL = wh.HailConfig(min_size_in=1.75, radius_km=3, annual_url="https://spc.test/{year}_hail.csv",
                     daily_url="https://spc.test/{day:%y%m%d}.csv")
X0, Y0 = 590000, 4520000
TO_WGS = Transformer.from_crs(32618, 4326, always_xy=True)
ROOF = shapely.transform(shapely.box(X0 + 200, Y0 - 320, X0 + 320, Y0 - 200), TO_WGS.transform, interleaved=False)


def polite(handler):
    return PoliteClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), backoff_s=0)


def raster(path, values, cell):
    with rasterio.open(path, "w", driver="GTiff", width=values.shape[1], height=values.shape[0], count=1, dtype="uint16",
                       crs="EPSG:32618", transform=from_origin(X0, Y0, cell, cell)) as out:
        out.write(values.astype("uint16"), 1)
    return str(path)


def scene(folder, day, roof_dn, sky=5, **properties):
    """Dark ground everywhere, one roof block at 200-320 m from the corner."""
    dn = np.full((60, 60), 2000)
    dn[20:32, 20:32] = roof_dn
    name = raster(folder / f"{day}_band.tif", dn, 10)
    scl = raster(folder / f"{day}_scl.tif", np.full((30, 30), sky), 20)
    return {"properties": {"datetime": f"{day}T15:00:00Z", "s2:processing_baseline": "05.11", **properties},
            "assets": {**{b: {"href": name} for b in ("B02", "B03", "B04", "B08")}, "SCL": {"href": scl}}}


def stac(items):
    return polite(lambda r: httpx.Response(200, json={"features": items, "links": []}))


async def test_roof_that_turns_white_gets_a_step_date(tmp_path):
    days = [date(2026, 5, 1) + timedelta(days=5 * n) for n in range(8)]
    items = [scene(tmp_path, d, 2500 if n < 4 else 7500) for n, d in enumerate(days)]  # 0.15, then 0.65
    got = await ac.SentinelAlbedoAdapter(stac(items), ALBEDO).check(ROOF, days[0], days[-1], dict.fromkeys(days, 10.0))
    assert (got.status, got.step_date, got.passes_used) == ("STEP_FOUND", days[4], 8)
    assert (got.albedo_first, got.albedo_last) == (0.15, 0.65)


async def test_image_readings_are_cached_per_roof_and_image(tmp_path):
    items = [{**scene(tmp_path, date(2026, 5, n), 2500), "id": f"s{n}"} for n in (1, 2)]
    adapter = ac.SentinelAlbedoAdapter(stac(items), ALBEDO, cache_path=tmp_path / "cache.json")
    first = await adapter.series(items, ROOF)
    gone = [{**i, "assets": {k: {"href": str(tmp_path / "gone.tif")} for k in i["assets"]}} for i in items]
    assert first == await adapter.series(gone, ROOF) and first[1] == 0  # second time nothing is opened
    assert (await adapter.series(gone, ROOF.buffer(0.0001)))[1] == 2  # another roof is not served from the cache


async def test_clouded_frosty_and_unreadable_passes_are_left_out(tmp_path):
    days = [date(2026, 1, 1) + timedelta(days=5 * n) for n in range(8)]
    items = [scene(tmp_path, d, 2500) for d in days]
    items[0] = scene(tmp_path, days[0], 9000, sky=9)  # cloud
    items[2]["assets"]["B02"] = {"href": str(tmp_path / "missing.tif")}
    cold = {d: (-5.0 if n == 1 else 10.0) for n, d in enumerate(days) if n != 3}  # day 3 has no temperature
    got = await ac.SentinelAlbedoAdapter(stac(items), ALBEDO).check(ROOF, days[0], days[-1], cold)
    assert (got.status, got.passes_listed, got.passes_used) == ("TOO_FEW_PASSES", 8, 4)


async def test_image_files_behind_a_login_are_reported_not_fetched():
    asset = {"href": "s3://eodata/x.jp2", "auth:refs": ["s3"]}
    item = {"properties": {"datetime": "2026-05-01T15:00:00Z"}, "assets": dict.fromkeys(ALBEDO.assets.values(), asset)}
    got = await ac.SentinelAlbedoAdapter(stac([item]), ALBEDO).check(ROOF, date(2026, 5, 1), date(2026, 5, 2), {})
    assert (got.status, got.step_date, got.passes_listed) == ("PIXELS_NEED_LOGIN", None, 1)


async def test_catalogue_pages_are_followed():
    def handler(request):
        second = "token" in json.loads(request.content)
        day = "2026-05-09" if second else "2026-05-01"
        links = [] if second else [{"rel": "next", "href": "https://stac.test/search", "body": {"token": "2"}}]
        return httpx.Response(200, json={"features": [{"properties": {"datetime": f"{day}T15:00:00Z"}}], "links": links})

    items = await ac.SentinelAlbedoAdapter(polite(handler), ALBEDO).passes(ROOF, date(2026, 5, 1), date(2026, 5, 10))
    assert len(items) == 2


@pytest.mark.parametrize("values,index", [
    ([0.2] * 3 + [0.6] * 3, 3), ([0.2] * 3 + [0.6, 0.6, 0.3, 0.6, 0.6, 0.6], 6),
    ([0.2] * 3 + [0.6] * 2, None), ([0.6] * 6, None), ([0.2] * 6, None), ([0.2] * 3 + [0.5] * 3, None),
])
def test_white_step_must_follow_dark_and_last(values, index):
    days = [date(2026, 5, 1) + timedelta(days=n) for n in range(len(values))]
    assert ac.find_white_step(list(zip(days, values)), ALBEDO) == (None if index is None else days[index])


@pytest.mark.parametrize("properties,asset,expected", [
    ({"s2:processing_baseline": "05.11"}, {}, (0.0001, -0.1)), ({"s2:processing_baseline": "03.01"}, {}, (0.0001, 0.0)),
    ({"processing:version": "05.12"}, {"raster:scale": 0.0001, "raster:offset": -0.1}, (0.0001, -0.1)),
    ({"earthsearch:boa_offset_applied": True}, {"raster:bands": [{"scale": 0.0001, "offset": -0.1}]}, (0.0001, 0.0)),
])
def test_reflectance_offset(properties, asset, expected):
    assert ac.reflectance_scale({"properties": properties}, asset) == expected


async def test_building_outline_must_be_unique():
    good = [{"the_geom": shapely.geometry.mapping(ROOF)}]
    assert (await ac.BuildingFootprintAdapter(polite(lambda r: httpx.Response(200, json=good))).outline("https://x.test", "1")).equals(ROOF)
    with pytest.raises(RuntimeError, match="got 0"):
        await ac.BuildingFootprintAdapter(polite(lambda r: httpx.Response(200, json=[]))).outline("https://x.test", "1")


async def test_weather_skips_thin_stations_and_counts_each_day_once(tmp_path, caplog):
    today, asked = date(2026, 1, 11), []

    def station(code, lon, name):
        return f"{code}  40.0000 {lon:9.4f}   10.0 NY {name:30}"

    def handler(request):
        asked.append(request.url.path)
        if request.url.path == "/list":
            return httpx.Response(200, text="\n".join([
                station("USC00000009", -74.0, "NOT AN AIRPORT"), station("USW00000002", -74.1, "FULL"),
                station("USW00000001", -74.0, "THIN"), station("USW00000003", -80.0, "FAR AWAY")]))
        assert request.url.params["stations"] == "USW00000001,USW00000002"
        rows = [{"STATION": "USW00000002", "DATE": str(date(2026, 1, 1) + timedelta(days=n)), "PRCP": "0.0", "TMAX": "5.0", "TMIN": "1.0"}
                for n in range(10)]
        rows[1] |= {"PRCP": "15.0", "TMAX": "-0.1"}  # rain and freeze on the same day
        rows[2] |= {"PRCP": "14.9", "TMAX": "0.0"}  # neither
        rows[3] |= {"TMAX": "-3.0"}
        return httpx.Response(200, json=rows + [{**rows[0], "STATION": "USW00000001"}])

    adapter = wh.NceiDailyAdapter(polite(handler), WEATHER, tmp_path)
    got = await adapter.delay_days(40.0, -74.0, today)
    assert (got.station_name, got.heavy_rain_days, got.freeze_days, got.disruption_days) == ("FULL", 1, 2, 2)
    assert "THIN reports only 1 days" in caplog.text
    assert (await adapter.minimum_temperatures(40.0, -74.0, date(2026, 1, 1), today))[date(2026, 1, 1)] == 1.0
    assert asked.count("/list") == 1  # the list is kept on disk
    assert await adapter.delay_days(10.0, 10.0, today) is None


async def test_hail_uses_yearly_files_then_daily_ones_and_caches_both(tmp_path):
    asked = []

    def handler(request):
        asked.append(request.url.path)
        if request.url.path == "/2025_hail.csv":
            return httpx.Response(200, text="om,date,mag,slat,slon\n1,2025-06-01,1.75,30.02,-97.0\n2,2025-06-02,1.5,30.0,-97.0\n")
        if request.url.path == "/260102.csv":
            return httpx.Response(200, text="Time,Size,Location,County,State,Lat,Lon,Comments\n1,200,A,B,TX,30.30,-97.00,x\n2,UNK,A,B,TX,30,-97,x\n")
        return httpx.Response(404 if "hail" in request.url.path else 200, text="Time,Size,Location,County,State,Lat,Lon,Comments\n")

    adapter = wh.SpcHailAdapter(polite(handler), HAIL, tmp_path)
    reports = await adapter.reports(date(2025, 1, 1), date(2026, 1, 4))
    assert len(reports) == 3 and reports[-1] == wh.HailReport(date(2026, 1, 2), 2.0, 30.3, -97.0)
    near, far = adapter.check(30.0, -97.0, reports), adapter.check(30.15, -97.0, reports)
    assert near.hit and near.hit_dates == [date(2025, 6, 1)] and near.max_size_in == 1.75
    assert not far.hit and far.nearest_large_hail_km > 3
    asked.clear()
    assert await adapter.reports(date(2025, 1, 1), date(2026, 1, 4)) == reports
    assert asked == ["/2026_hail.csv"]  # only the check for a new yearly file


def test_p1_fills_two_columns_and_leaves_p0_text_alone(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("ticker,irr,p1_roof_albedo_step_date,p1_hail_hit_flag,label\nUE,0.0120,,,\"a, b\"\nUE,,,,c\n", encoding="utf-8")
    assert p1.fill_p1_columns(path, [date(2026, 5, 1), None], [False, None])
    assert path.read_text(encoding="utf-8").split() == ["ticker,irr,p1_roof_albedo_step_date,p1_hail_hit_flag,label", "UE,0.0120,2026-05-01,False,\"a,", "b\"", "UE,,,,c"]


@pytest.mark.parametrize("label,size,roof,status", [
    ("Developing new pad for First Bank", "50000", {}, "NOT_ELIGIBLE_NEW_PAD"), ("Kmart box", "", {}, "NOT_ELIGIBLE_SIZE_UNKNOWN"),
    ("Kmart box", "10000.0", {}, "NOT_ELIGIBLE_TOO_SMALL"), ("Kmart box", "25000.0", None, "NO_ROOF_OUTLINE"),
])
def test_boxes_the_roof_check_cannot_judge(label, size, roof, status):
    assert p1.not_eligible(label, size, roof, ALBEDO).status == status
    assert p1.not_eligible("Kmart box", "25000.0", {}, ALBEDO) is None


def test_waterfall_steps_and_labels():
    table = pd.DataFrame({"q": ["2027Q4", "2027Q2", "2027Q4"], "annual_cash_base_rent_usd": [3.0, 1.0, 2.0]})
    steps = plots.waterfall_steps(table, "q")
    assert [plots.quarter_text(q) for q in steps.index] == ["2027 Q2", "2027 Q4"]
    assert steps.added.tolist() == [1, 5] and steps.before.tolist() == [0, 1]
    assert plots.short_label("UE-plaza-at-woodbridge", "Developing new pad for Cava and small shops") == "Plaza at Woodbridge: Cava and small shops"
    assert plots.short_label("UE-x", "Pad for Veterinary Emergency Group and two spec tenants") == "X: Veterinary Emergency Group…"
    assert (plots.money(48_000), plots.money(6_948_000)) == ("<$0.1M", "$6.9M")


def test_chart_is_written_at_300_dpi(tmp_path):
    row = {"property_id": "UE-a", "anchor_box_label": "Box with Shop", "annual_cash_base_rent_usd": 1e6, "permit_id": None,
           "expected_cash_rent_quarter_low": "2027Q1", "expected_cash_rent_quarter": "2027Q2", "expected_cash_rent_quarter_high": "2027Q3",
           "management_target_quarter": "2027Q2", "as_of_utc": "2026-12-31T00:00:00Z"}
    pd.DataFrame([row, {**row, "permit_id": "P1", "management_target_quarter": "2026Q4"}]).to_csv(tmp_path / "t.csv", index=False)
    with Image.open(plots.render(tmp_path / "t.csv", tmp_path / "o.png", "credit")) as image:
        assert round(image.info["dpi"][0]) == 300
