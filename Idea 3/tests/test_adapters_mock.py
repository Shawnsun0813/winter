"""Offline tests for every adapter: httpx.MockTransport, a synthetic GeoTIFF and a synthetic LAZ tile."""

import io
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.affinity import translate
from shapely.geometry import MultiPolygon, Point, box, mapping

from dataselection.adapters import http as h
from dataselection.adapters.arcgis import ArcGisLayer
from dataselection.adapters.census_geocoder import CensusPlaceAdapter
from dataselection.adapters.epa_air_receptors import AirDataAdapter, HifldHospitalAdapter, NcesSchoolAdapter
from dataselection.adapters.fiber_peering import PeeringDbAdapter
from dataselection.adapters.noaa_asos_landsat import AsosAdapter, OpenMeteoAdapter, station_weather
from dataselection.adapters.usa_structures import UsaStructuresAdapter
from dataselection.adapters.usgs_lidar_seismic import AwsEptAdapter, HeightResolver, NfhlAdapter, PlanetaryNdsmAdapter, SeismicAdapter
from dataselection.adapters.utility_ica import GenerationFieldError, UtilityIcaAdapter
from dataselection.config import ROOT, load_yaml
from dataselection.spatial_funnel import projector

CFG = load_yaml("utility_endpoints.yaml")
SRC, QUERY, PGE = CFG["sources"], CFG["query"], CFG["utilities"]["pge_grip"]
RULES = SRC["height_rules"]
UTM_TO_WGS = projector(32610, 4326)
BUILDING_UTM = box(577_000, 4_160_000, 577_080, 4_160_060)
BUILDING = UTM_TO_WGS(BUILDING_UTM)


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def form(req: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


class FakeArcGis:
    """Serves ?f=pjson metadata, returnIdsOnly and objectIds queries, and records every request."""

    def __init__(self, rows, name="LineDetail", fields=(), geometry=None):
        self.rows, self.meta = rows, {"name": name, "maxRecordCount": 2000, "fields": [{"name": f, "type": "esriFieldTypeDouble"} for f in fields]}
        self.geometry, self.posts = geometry, []

    def __call__(self, req):
        if req.method == "GET":
            return httpx.Response(200, json=self.meta)
        f = form(req)
        self.posts.append(f)
        if f.get("returnIdsOnly") == "true":
            return httpx.Response(200, json={"objectIds": list(range(len(self.rows)))})
        ids = [int(i) for i in f["objectIds"].split(",")] if "objectIds" in f else range(len(self.rows))
        if f["f"] == "geojson":
            return httpx.Response(200, json={"features": [{"properties": self.rows[i], "geometry": self.geometry} for i in ids]})
        return httpx.Response(200, json={"features": [{"attributes": self.rows[i]} for i in ids]})


# --- shared HTTP -----------------------------------------------------------------------------------------------------

async def test_request_retries_then_succeeds_and_gives_up():
    calls = []

    def flaky(req):
        calls.append(1)
        return httpx.Response(503 if len(calls) < 3 else 200, json={"ok": True})

    assert await h.request_json(client(flaky), "GET", "http://x", backoff_s=0) == {"ok": True}
    with pytest.raises(h.SourceError, match="after 2 attempts"):
        await h.request(client(lambda r: httpx.Response(503)), "GET", "http://x", attempts=2, backoff_s=0)
    with pytest.raises(h.SourceError, match="404"):
        await h.request(client(lambda r: httpx.Response(404)), "GET", "http://x")
    with pytest.raises(h.SourceError, match="bad where"):  # ArcGIS reports errors with HTTP 200
        await h.request_json(client(lambda r: httpx.Response(200, json={"error": "bad where"})), "GET", "http://x")


async def test_arcgis_chunks_1201_ids_into_500s():
    fake = FakeArcGis([{"A": i} for i in range(1201)])
    layer = ArcGisLayer(client(fake), "http://x/3", chunk_size=500)
    rows = await layer.fetch(await layer.object_ids(bbox=[-122, 37, -121, 38]), ["A"], geometry=False)
    assert sorted(r["properties"]["A"] for r in rows) == list(range(1201))
    assert fake.posts[0]["returnIdsOnly"] == "true" and fake.posts[0]["geometryType"] == "esriGeometryEnvelope"
    assert sorted(len(p["objectIds"].split(",")) for p in fake.posts[1:]) == [201, 500, 500]


# --- Layer 1 ---------------------------------------------------------------------------------------------------------

LINE = mapping(Point(-122.1, 37.6).buffer(0.001).exterior)


def pge(rows, **kw):
    fields = ["FeederId", "LoadCapacity_kW", "GenCapacity_kW", "GenericPVCapacity_kW"]
    fake = FakeArcGis(rows, fields=kw.pop("fields", fields), geometry=LINE, **kw)
    return fake, UtilityIcaAdapter(client(fake), PGE, QUERY, CFG["forbidden_field_pattern"])


def section(kw):
    return {"FeederId": "1", "FeederName": "F 1", "LoadCapacity_kW": kw, "voltage_kv": 12, "phase_cnt": 3}


async def test_load_ica_only():
    fake, ica = pge([section(3000), section(8123), section(None), section(2999)])
    schema = await ica.inspect()
    assert schema["load_field"] == "LoadCapacity_kW"
    assert schema["excluded_generation_fields"] == ["GenCapacity_kW", "GenericPVCapacity_kW"]
    got = await ica.fetch_sections([-122.3, 37.3, -121.8, 37.9], 3.0)
    assert [s["section_load_mw"] for s in got] == [3.0, pytest.approx(8.123)]
    assert "LoadCapacity_kW >= 3000" in fake.posts[0]["where"]
    assert not any("Gen" in p.get("outFields", "") or "PV" in p.get("outFields", "") for p in fake.posts)


@pytest.mark.parametrize("field", ["GenCapacity_kW", "GenericPVCapacity_kW", "gen_hosting_capacity", "ica_overall_pv", "uniform_generation"])
def test_generation_fields_are_rejected_before_any_request(field):
    with pytest.raises(GenerationFieldError):
        UtilityIcaAdapter(client(lambda r: httpx.Response(500)), {**PGE, "load_field": field}, QUERY, CFG["forbidden_field_pattern"])


async def test_generation_layer_and_missing_field_are_rejected():
    with pytest.raises(GenerationFieldError):
        await pge([], name="ICA - Generation Thermal")[1].inspect()
    with pytest.raises(KeyError):
        await pge([], fields=["Other"])[1].inspect()


async def test_every_configured_utility_uses_a_load_field():
    for cfg in CFG["utilities"].values():
        UtilityIcaAdapter(client(lambda r: httpx.Response(500)), cfg, QUERY, CFG["forbidden_field_pattern"])


async def test_text_load_field_is_filtered_client_side():
    cfg = CFG["utilities"]["sce_drpep"]
    fake = FakeArcGis([{"circuit_name": "Aha", "circuit_voltage": "12", "ica_overall_load": v} for v in ("3.04", "1.43", "")], geometry=LINE)
    got = await UtilityIcaAdapter(client(fake), cfg, QUERY, CFG["forbidden_field_pattern"]).fetch_sections([0, 0, 1, 1], 3.0)
    assert [s["section_load_mw"] for s in got] == [3.04] and fake.posts[0]["where"] == "1=1"


async def test_bank_limit_keeps_lowest_row():
    fake, ica = pge([{"feeder_id": "1", "load_hosting_capacity": v, "bank_id": b} for v, b in ((9.0, "a"), (5.59, "b"), (None, "c"))])
    assert (await ica.fetch_limits("bank_table", ["1"]))["1"] == {"load_mw": 5.59, "bank_id": "b", "bank_capacity": None}
    assert "gen_hosting_capacity" not in fake.posts[1]["outFields"]
    assert await ica.fetch_limits("missing_table", ["1"]) == {} and await ica.fetch_limits("bank_table", []) == {}


# --- Layers 2 and 3a -------------------------------------------------------------------------------------------------

async def test_peeringdb_core_filter_and_cache(tmp_path):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        base = {"name": "n", "city": "c", "latitude": 37.4, "longitude": -121.9}
        return httpx.Response(200, json={"data": [
            {**base, "id": 1, "ix_count": 13, "net_count": 304}, {**base, "id": 2, "ix_count": 1, "net_count": 304},
            {**base, "id": 3, "ix_count": 5, "net_count": 50, "latitude": None},
        ]})

    pdb = PeeringDbAdapter(client(handler), SRC["peeringdb"], h.JsonCache(tmp_path))
    assert [f["fac_id"] for f in await pdb.core_facilities()] == [1]
    await pdb.core_facilities()
    assert len(calls) == 1  # second call came from disk
    assert await pdb.network_count(1) == 3 and calls[-1].endswith("/netfac")


async def test_usa_structures_flags_warehouse_class():
    rows = [{"BUILD_ID": i, "OCC_CLS": a, "PRIM_OCC": b, "HEIGHT": 10.2} for i, (a, b) in enumerate([("Industrial", "Light"), ("Education", "Pre-K - 12 Schools")])]
    fake = FakeArcGis(rows, geometry=mapping(BUILDING))
    got = await UsaStructuresAdapter(client(fake), SRC["usa_structures"], QUERY).fetch_buildings([0, 0, 1, 1], 40_000, 120_000)
    assert [b["is_warehouse_class"] for b in got] == [True, False]
    assert got[0]["height_attr_m"] == 10.2  # metres in, metres out
    assert "FEMA / ORNL" in UsaStructuresAdapter.source and "CC BY 4.0" in UsaStructuresAdapter.source


def test_forbidden_footprint_source_is_absent():
    word = "over" + "ture"
    files = [p for d in ("src", "tests", "config") for p in (ROOT / d).rglob("*") if p.suffix in {".py", ".yaml"}]
    assert files and not [p for p in [*files, ROOT / "pyproject.toml"] if word in p.read_text(encoding="utf-8").lower()]


def test_coverage_config_has_no_source_pkgs():
    assert "source_pkgs" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


# --- Layer 3b: height tiers ------------------------------------------------------------------------------------------

GROUND_M = 6.0


def stac_client():
    tile = mapping(UTM_TO_WGS(box(576_000, 4_159_000, 578_000, 4_161_000)))

    def handler(req):
        c = req.url.params["collections"]
        assert c in ("3dep-lidar-dsm", "3dep-seamless")  # the HAG layer reads flat warehouse roofs as ground
        gsds = [30, 10] if c == "3dep-seamless" else [2]
        return httpx.Response(200, json={"features": [
            {"id": f"T{g}", "geometry": tile, "properties": {"gsd": g}, "assets": {"data": {"href": f"{c}-{g}"}}} for g in gsds
        ]})

    return client(handler)


def write_rasters(folder: Path, roof_m: float):
    """Surface tile in the live tiles' compound CRS and a bare-earth tile in degrees; returns the href signer."""
    z = np.full((200, 200), GROUND_M, "float32")
    tf = from_origin(576_900, 4_160_200, 2, 2)
    r0, c0 = rasterio.transform.rowcol(tf, 577_000, 4_160_060)
    z[r0 : r0 + 30, c0 : c0 + 40] = GROUND_M + roof_m
    lon, lat = BUILDING.centroid.coords[0]
    dem = (np.full((60, 60), GROUND_M, "float32"), from_origin(lon - 0.003, lat + 0.003, 0.0001, 0.0001), "EPSG:4269")
    for name, (data, transform, crs) in {"3dep-lidar-dsm-2": (z, tf, "EPSG:32610+5703"), "3dep-seamless-10": dem}.items():
        with rasterio.open(folder / f"{name}.tif", "w", driver="GTiff", width=data.shape[1], height=data.shape[0], count=1, dtype="float32", crs=crs, transform=transform, nodata=-9999) as ds:
            ds.write(data, 1)
    return lambda href: str(folder / f"{href}.tif")


async def test_tier1_surface_minus_ground_reads_roof_height(tmp_path):
    tier1 = PlanetaryNdsmAdapter(stac_client(), SRC["planetary_computer"], RULES, sign=write_rasters(tmp_path, 11.0))
    assert await tier1.load_items([-122.3, 37.4, -121.9, 37.8]) == 1
    assert len(tier1.ground) == 1  # the 30 m ground model is ignored
    hit = await tier1.height(BUILDING)
    assert hit["tier"] == "PC_3DEP_HAG_COG" and hit["flatness_std_m"] < 0.01
    assert hit["p95_m"] == pytest.approx(11.0) and hit["p50_m"] == pytest.approx(11.0)  # above ground, not above sea level
    assert await tier1.height(UTM_TO_WGS(box(600_000, 4_160_000, 600_080, 4_160_060))) is None  # outside every tile
    tier1.sign = lambda _: str(tmp_path / "missing.tif")
    assert await tier1.height(BUILDING) is None  # unreadable tile falls through, never raises
    tier1.ground = []
    assert await tier1.height(BUILDING) is None  # no bare-earth model, no height


def laz_tile(roof_m: float) -> bytes:
    laspy = pytest.importorskip("laspy")
    rng = np.random.default_rng(0)
    west, south, east, north = BUILDING_UTM.bounds
    roof = np.column_stack([rng.uniform(west, east, 3000), rng.uniform(south, north, 3000), np.full(3000, 6.0 + roof_m), np.ones(3000)])
    g = np.column_stack([rng.uniform(west - 30, east + 30, 4000), rng.uniform(south - 30, north + 30, 4000), np.full(4000, 6.0), np.full(4000, 2)])
    g = g[(g[:, 0] < west) | (g[:, 0] > east) | (g[:, 1] < south) | (g[:, 1] > north)]
    pts = np.vstack([roof, g, [[(west + east) / 2, (south + north) / 2, 900.0, 18]]])  # one bird strike, class 18
    from pyproj import Transformer

    x, y = Transformer.from_crs(32610, 3857, always_xy=True).transform(pts[:, 0], pts[:, 1])
    las = laspy.create(point_format=6, file_version="1.4")
    las.header.scales, las.header.offsets = [0.01] * 3, [x.min(), y.min(), 0]
    las.x, las.y, las.z, las.classification = x, y, pts[:, 2], pts[:, 3].astype("uint8")
    buf = io.BytesIO()
    las.write(buf, do_compress=True)
    return buf.getvalue()


def ept_client(blob: bytes, log: list | None = None):
    cx, cy = projector(32610, 3857)(BUILDING_UTM.centroid).coords[0]

    def handler(req):
        path = req.url.path
        if log is not None:
            log.append(path)
        if "BROKEN" in path:
            return httpx.Response(404)
        if path.endswith("ept.json"):
            far = 1e6 if "FAR" in path else 0
            return httpx.Response(200, json={"bounds": [cx - 500 + far, cy - 500, -500, cx + 500 + far, cy + 500, 500], "span": 128})
        if path.endswith("ept-hierarchy/0-0-0-0.json"):
            return httpx.Response(200, json={"0-0-0-0": 7001, "1-0-0-0": -1})
        if path.endswith("ept-hierarchy/1-0-0-0.json"):
            return httpx.Response(200, json={"1-0-0-0": 0})
        return httpx.Response(200, content=blob)

    return client(handler)


def ept(blob, projects, log=None):
    return AwsEptAdapter(ept_client(blob, log), SRC["aws_ept"], RULES, projects, 32610)


async def test_tier2_ept_measures_roof_above_local_ground():
    log = []
    a = ept(laz_tile(10.4), ["BROKEN", "FAR", "GOOD"], log)
    hit = await a.height(BUILDING)
    assert hit["tier"] == "AWS_3DEP_EPT" and hit["detail"] == "GOOD"
    assert hit["p95_m"] == pytest.approx(10.4, abs=0.05)  # noise point at 900 m ignored
    await a.height(BUILDING)
    assert sum(p.endswith("GOOD/ept.json") for p in log) == 1  # index files are fetched once
    assert await a.height(UTM_TO_WGS(box(577_000, 4_160_000, 577_004, 4_160_004))) is None  # erodes to nothing
    assert await ept(laz_tile(10.4), ["FAR"]).height(BUILDING) is None


async def test_tier_order_and_attribute_fallback(tmp_path):
    hag = PlanetaryNdsmAdapter(stac_client(), SRC["planetary_computer"], RULES, sign=write_rasters(tmp_path, 12.0))
    blind_ept = ept(b"", ["BROKEN"])
    fallback = await HeightResolver(hag, blind_ept).resolve(BUILDING, 9.9)  # no STAC items loaded yet
    assert fallback["tier"] == "USA_STRUCTURES_HEIGHT_FALLBACK" and fallback["p95_m"] == 9.9 and fallback["uncertainty_m"] == 1.5
    assert await HeightResolver(hag, blind_ept).resolve(BUILDING, None) is None
    await hag.load_items([0, 0, 1, 1])
    assert (await HeightResolver(hag, ept(laz_tile(10.4), ["GOOD"])).resolve(BUILDING, 9.9))["tier"] == "PC_3DEP_HAG_COG"


async def test_flood_and_seismic():
    rows = [{"FLD_ZONE": "AE", "ZONE_SUBTY": None}, {"FLD_ZONE": "X", "ZONE_SUBTY": "0.2 PCT"}]
    nfhl = NfhlAdapter(client(FakeArcGis(rows, geometry=mapping(BUILDING.buffer(0.001)))), SRC["nfhl"])
    nfhl.index(await nfhl.fetch([-123, 37, -121, 38]))
    split = MultiPolygon([BUILDING, translate(BUILDING, 0.01)])  # real footprints can have several parts
    for shape_ in (BUILDING, split):
        assert nfhl.zones(shape_) == [{"zone": "AE", "subtype": ""}, {"zone": "X", "subtype": "0.2 PCT"}]
    assert nfhl.zones(translate(BUILDING, 1.0)) == []  # unmapped is reported as empty, not as safe
    quake = client(lambda r: httpx.Response(200, json={"response": {"data": {"pga": 0.712}}}))
    assert await SeismicAdapter(quake, SRC["usgs_seismic"]).pga_g(Point(-122, 37.5)) == 0.712


# --- Layers 4 and 5 --------------------------------------------------------------------------------------------------

ASOS_CSV = "station,valid,tmpc,relh,drct,sknt\nHWD,2016-12-01 00:54,12.22,74.26,320.00,3.00\nHWD,2016-12-01 01:54,M,80,M,M\n"


async def test_asos_parses_missing_values_and_caches(tmp_path):
    calls = []
    cl = client(lambda r: (calls.append(r.url), httpx.Response(200, text=ASOS_CSV))[1])
    a = AsosAdapter(cl, SRC["asos"], tmp_path)
    df = await a.hourly("HWD", date(2026, 12, 1))
    await a.hourly("HWD", date(2026, 12, 1))
    assert len(calls) == 1 and calls[0].params["year1"] == "2016"
    assert df["t_db_c"].iloc[0] == 12.22 and np.isnan(df["t_db_c"].iloc[1])


async def test_weather_falls_back_to_open_meteo():
    def handler(req):
        if "mesonet" in req.url.host:
            return httpx.Response(200, text="ERROR: no data")
        return httpx.Response(200, json={"hourly": {"temperature_2m": [10], "relative_humidity_2m": [50], "wind_direction_10m": [270], "wind_speed_10m": [None]}})

    cl = client(handler)
    df, source = await station_weather(AsosAdapter(cl, SRC["asos"], None), OpenMeteoAdapter(cl, SRC["open_meteo"]), "HWD", 37.6, -122.1, date(2026, 12, 1))
    assert source == OpenMeteoAdapter.source and df["t_db_c"].iloc[0] == 10 and np.isnan(df["wind_speed"].iloc[0])


async def test_airdata_newest_year_in_range_wins(tmp_path):
    head = "Latitude,Longitude,Parameter Code,Pollutant Standard,Year,Arithmetic Mean,Local Site Name,Completeness Indicator\n"
    rows = {2025: "34.0,-118.2,88101,PM25 Annual 2024,2025,11.0,LA,Y\n", 2024: "37.74,-122.17,88101,PM25 Annual 2024,2024,6.1,Oakland,Y\n"}

    def handler(req):
        year = 2025 if "2025" in req.url.path else 2024
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("a.csv", head + rows[year])
        return httpx.Response(200, content=buf.getvalue())

    a = AirDataAdapter(client(handler), SRC["aqs"], tmp_path)
    await a.load()
    near = a.nearest("pm25", 37.7, -122.2)  # 2025 has only a Los Angeles monitor, so 2024 is used
    assert (near["name"], near["year"], near["value"]) == ("Oakland", 2024, 6.1) and 4_000 < near["distance_m"] < 6_000
    assert a.nearest("no2", 37.7, -122.2) is None


async def test_receptor_layers():
    school = client(FakeArcGis([{"NAME": "A School", "LAT": 37.6, "LON": -122.1}]))
    assert len(await NcesSchoolAdapter(school, SRC["nces_public"], SRC["nces_private"]).points([0, 0, 1, 1])) == 2  # public + private
    fake = FakeArcGis([{"NAME": "H", "LATITUDE": 37.6, "LONGITUDE": -122.1}])
    assert await HifldHospitalAdapter(client(fake), SRC["hifld_hospitals"]).points([0, 0, 1, 1]) == [{"name": "H", "lat": 37.6, "lon": -122.1}]
    assert fake.posts[0]["where"] == "STATUS = 'OPEN'"


async def test_census_place():
    geo = {"result": {"geographies": {"Incorporated Places": [{"BASENAME": "Hayward"}], "Counties": [{"NAME": "Alameda County"}]}}}
    assert await CensusPlaceAdapter(client(lambda r: httpx.Response(200, json=geo)), SRC["census_geocoder"]).place(37.6, -122.1) == "Hayward, Alameda County"
    assert await CensusPlaceAdapter(client(lambda r: httpx.Response(404)), SRC["census_geocoder"]).place(37.6, -122.1) == ""
