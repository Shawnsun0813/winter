"""Shared core: geometry (100% coverage gate), contracts and the windowed reader."""
import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest
import rasterio
from pydantic import ValidationError
from rasterio.transform import from_origin
from shapely.geometry import MultiPolygon, box

from orbital_core import geometry as g
from orbital_core.env import GDAL_HTTP_ENV, configure_gdal_env
from orbital_core.models import (
    DualSeriesA2Output,
    EquityPeriod,
    LowMidHighRange,
    SensorObservationBase,
    resolve_equity_share,
)
from orbital_core.stac_window import read_cog_window, to_vsicurl


@pytest.mark.parametrize(
    "lon,lat,epsg",
    [(-87.145, 41.63, 32616), (-5.7358, 43.5246, 32630), (112.64, -7.14, 32749), (180.0, 10.0, 32660)],
)
def test_utm_zone(lon, lat, epsg):
    assert g.determine_utm_crs(lon, lat).to_epsg() == epsg


def test_utm_rejects_poles():
    with pytest.raises(ValueError):
        g.determine_utm_crs(0.0, 89.0)


def _area(poly):
    return g.erode_geometry_meters(poly, 0.0)[1]


def test_buffer_ring_and_erosion_areas():
    core = g.buffer_point_meters(-87.145, 41.63, 200.0)
    assert _area(core) == pytest.approx(math.pi * 200**2, rel=0.01)
    ring = g.build_annular_ring_meters(core, 100.0, 400.0)
    assert _area(ring) == pytest.approx(math.pi * (600**2 - 300**2), rel=0.01)
    assert not ring.intersects(core)
    eroded, area = g.erode_geometry_meters(core, 30.0)
    assert area == pytest.approx(math.pi * 170**2, rel=0.01)
    assert core.contains(eroded)


def test_erosion_handles_multipolygon_and_vanishing_shapes():
    big, tiny = g.buffer_point_meters(10.0, 50.0, 100.0), g.buffer_point_meters(10.01, 50.0, 20.0)
    assert g.erode_geometry_meters(MultiPolygon([big, tiny]), 30.0)[1] == pytest.approx(math.pi * 70**2, rel=0.01)
    empty, area = g.erode_geometry_meters(tiny, 30.0)
    assert empty.is_empty and area == 0.0


@pytest.mark.parametrize(
    "call",
    [
        lambda: g.buffer_point_meters(0, 0, 0),
        lambda: g.build_square_meters(0, 0, 0),
        lambda: g.erode_geometry_meters(box(0, 0, 1, 1), -1),
        lambda: g.build_annular_ring_meters(box(0, 0, 1, 1), 400, 100),
        lambda: g.compute_sar_polygon_enl_and_se_db(0),
    ],
)
def test_bad_inputs_raise(call):
    with pytest.raises(ValueError):
        call()


def test_enl_gate_matches_spec():
    enl, se = g.compute_sar_polygon_enl_and_se_db(62_600.0)
    assert enl == pytest.approx(600.0, abs=0.2)
    assert se == pytest.approx(4.3429448 / math.sqrt(enl))


@pytest.mark.parametrize("lon2,lat2,expected", [(0, 1, 0), (1, 0, 90), (0, -1, 180), (-1, 0, 270)])
def test_cardinal_bearings(lon2, lat2, expected):
    assert g.compute_forward_azimuth_deg(0, 0, lon2, lat2) == pytest.approx(expected, abs=1e-6)


def test_distance_one_degree():
    assert g.compute_distance_km(0, 0, 1, 0) == pytest.approx(111.195, abs=0.01)


def test_wind_is_from_not_to():
    # Monitor due east of the plant: a WEST wind (from 270) carries the plume to it.
    assert g.is_monitor_downwind(90.0, 270.0)
    assert not g.is_monitor_downwind(90.0, 90.0)
    # Cone edges, and wrap-around north.
    assert g.is_monitor_downwind(90.0, 300.0) and not g.is_monitor_downwind(90.0, 301.0)
    assert g.is_monitor_downwind(350.0, 190.0)
    assert g.plume_offset_deg(90.0, 90.0) == pytest.approx(180.0)


# ---- contracts -------------------------------------------------------------
def test_low_mid_high():
    assert LowMidHighRange(low=0.1, mid=0.2, high=0.3).mid == 0.2
    for bad in [(0.3, 0.2, 0.4), (0.1, 0.5, 0.4), (0.1, float("nan"), 0.4)]:
        with pytest.raises(ValidationError):
            LowMidHighRange(low=bad[0], mid=bad[1], high=bad[2])


def test_equity_schedule_switch_day():
    schedule = [
        EquityPeriod(effective_from=date(2000, 1, 1), effective_to=date(2024, 6, 29), equity_share=0.1926),
        EquityPeriod(effective_from=date(2024, 6, 30), equity_share=0.3218),
    ]
    assert resolve_equity_share(schedule, date(2024, 6, 29)) == 0.1926
    assert resolve_equity_share(schedule, date(2024, 6, 30)) == 0.3218
    with pytest.raises(ValueError):
        resolve_equity_share(schedule, date(1999, 1, 1))
    with pytest.raises(ValueError):
        resolve_equity_share(schedule + schedule[1:], date(2025, 1, 1))
    with pytest.raises(ValidationError):
        EquityPeriod(effective_from=date(2024, 1, 2), effective_to=date(2024, 1, 1), equity_share=0.5)


def test_observation_is_bitemporal():
    now = datetime(2026, 12, 12, 16, 51, tzinfo=timezone.utc)
    base = dict(site_id="X", event_time_utc=now, source_attribution="test")
    assert SensorObservationBase(knowledge_time_utc=now + timedelta(hours=6), **base).is_valid
    with pytest.raises(ValidationError):
        SensorObservationBase(knowledge_time_utc=now - timedelta(hours=1), **base)
    with pytest.raises(ValidationError):
        SensorObservationBase(knowledge_time_utc=datetime(2026, 12, 13), **base)


def test_a2_output_refuses_a_blended_field():
    assert DualSeriesA2Output().adsb_flow_series == []
    with pytest.raises(ValidationError):
        DualSeriesA2Output(blended_score=[1.0])


# ---- windowed reader -------------------------------------------------------
@pytest.fixture()
def utm_raster(tmp_path):
    """100 x 100 px, 20 m grid in UTM 16N, each pixel holding its own column number."""
    from pyproj import Transformer

    x, y = Transformer.from_crs(4326, 32616, always_xy=True).transform(-87.145, 41.63)
    path = tmp_path / "band.tif"
    data = np.tile(np.arange(1, 101, dtype="uint16"), (100, 1))
    with rasterio.open(
        path, "w", driver="GTiff", width=100, height=100, count=1, dtype="uint16",
        crs="EPSG:32616", transform=from_origin(x - 1000, y + 1000, 20, 20), nodata=0,
    ) as dst:
        dst.write(data, 1)
    return str(path)


def test_window_is_reprojected_before_reading(utm_raster):
    core = g.buffer_point_meters(-87.145, 41.63, 100.0)
    read = read_cog_window(utm_raster, core, {"core": core})
    assert read.is_valid and read.nodata_ratio == 0.0
    assert read.data.shape[0] in (10, 11, 12)
    # The raster centre is column 50/51, so the core must average there.
    assert read.data[read.masks["core"]].mean() == pytest.approx(50.5, abs=0.6)
    assert read.decoded_bytes < 250_000


def test_window_flags_problems(utm_raster, tmp_path):
    far = read_cog_window(utm_raster, g.buffer_point_meters(-86.9, 41.63, 100.0))
    assert not far.is_valid and "window_is_all_nodata" in far.warnings
    huge = read_cog_window(utm_raster, g.buffer_point_meters(-87.145, 41.63, 9000.0))
    assert not huge.is_valid and "cap" in huge.warnings[0]
    assert not read_cog_window(str(tmp_path / "missing.tif"), box(0, 0, 1, 1)).is_valid
    no_crs = tmp_path / "nocrs.tif"
    with rasterio.open(no_crs, "w", driver="GTiff", width=2, height=2, count=1, dtype="uint8",
                       transform=from_origin(0, 2, 1, 1)) as dst:
        dst.write(np.ones((1, 2, 2), dtype="uint8"))
    assert "no CRS" in read_cog_window(str(no_crs), box(0, 0, 1, 1)).warnings[0]


def test_env_and_vsicurl():
    assert set(configure_gdal_env()) == set(GDAL_HTTP_ENV)
    assert to_vsicurl("https://a/b.tif") == "/vsicurl/https://a/b.tif"
    assert to_vsicurl("C:/b.tif") == "C:/b.tif"


def test_square_has_the_requested_side():
    box = g.build_square_meters(-87.1411, 41.63626, 60.0)
    _, area = g.erode_geometry_meters(box, 0.0)
    assert area == pytest.approx(3600.0, rel=1e-3)
    assert box.centroid.x == pytest.approx(-87.1411, abs=1e-6) and box.centroid.y == pytest.approx(41.63626, abs=1e-6)
