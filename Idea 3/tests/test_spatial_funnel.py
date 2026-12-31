import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon, box

from dataselection import spatial_funnel as sf

TO_UTM = sf.projector(4326, 32610)


def test_distance_and_bearing():
    assert sf.distance_km(37.0, -122.0, 38.0, -122.0) == pytest.approx(111.0, abs=0.2)
    assert sf.bearing_deg(37.0, -122.0, 38.0, -122.0) == pytest.approx(0.0, abs=1e-6)
    assert sf.bearing_deg(37.0, -122.0, 37.0, -121.9) == pytest.approx(90.0, abs=0.1)


def test_nearest_site():
    sites = [{"id": "far", "lat": 38.0, "lon": -122.0}, {"id": "near", "lat": 37.01, "lon": -122.0}]
    site, km = sf.nearest_site(37.0, -122.0, sites)
    assert site["id"] == "near" and km == pytest.approx(1.11, abs=0.01)
    with pytest.raises(ValueError):
        sf.nearest_site(37.0, -122.0, [])


def test_min_distance_matches_scalar_version():
    sites = [{"lat": 38.0, "lon": -122.0}, {"lat": 37.01, "lon": -122.0}]
    got = sf.min_distance_km(np.array([37.0, 37.9]), np.array([-122.0, -122.0]), sites)
    assert got == pytest.approx([sf.nearest_site(37.0, -122.0, sites)[1], sf.nearest_site(37.9, -122.0, sites)[1]])


def test_footprint_area_of_known_square_metres():
    assert sf.footprint_sqft(box(0, 0, 100, 50)) == pytest.approx(5000 * 10.76391)


def test_range_is_inclusive():
    assert sf.in_range(40_000, 40_000, 120_000) and sf.in_range(120_000, 40_000, 120_000)
    assert not sf.in_range(39_999.9, 40_000, 120_000)


def test_effective_capacity_is_tightest_known_limit():
    # Real PG&E pattern: NEWARK 21KV 2110 shows 13.01 MW on the wire but 5.59 MW at the bank.
    assert sf.effective_load_hc_mw(13.01, 13.01, 5.59) == 5.59
    assert sf.effective_load_hc_mw(4.0, None, None) == 4.0


def test_feeder_index():
    building = box(0, 0, 50, 50)
    near = {"geometry_utm": LineString([(100, 0), (100, 50)]), "load_hc_mw": 3.5, "id": "near"}
    tie = {"geometry_utm": LineString([(-50, 0), (-50, 50)]), "load_hc_mw": 6.0, "id": "tie"}
    far = {"geometry_utm": LineString([(400, 0), (400, 50)]), "load_hc_mw": 12.0, "id": "far"}
    hit, dist = sf.FeederIndex([near, tie, far]).nearest(building, 300)
    assert hit["id"] == "tie" and dist == pytest.approx(50)
    assert sf.FeederIndex([far]).nearest(building, 300) is None
    assert sf.FeederIndex([]).nearest(building, 300) is None


def test_flood_and_height_filters():
    assert sf.is_flood_excluded(["X", " ae "], ["A", "AE", "VE"])
    assert not sf.is_flood_excluded(["X"], ["A", "AE", "VE"])
    assert sf.passes_height(9.5, 9.5) and not sf.passes_height(9.49, 9.5)


def test_plume_bearings_are_opposite_the_wind():
    # Wind FROM the west (270) carries exhaust TOWARD the east (90). Calm and missing hours are ignored.
    assert sf.prevailing_plume_bearings([270, 270, 270, 0, np.nan], [5, 5, 5, 0.0, 9], top_n=2) == [90.0]
    assert sf.prevailing_plume_bearings([np.nan], [3.0]) == []


def test_downwind_cone_wraps_north():
    assert sf.in_downwind_cone(350, [10], 35)
    assert not sf.in_downwind_cone(300, [10], 35)
    assert not sf.in_downwind_cone(10, [], 35)


def test_count_receptors_measures_from_building_edge():
    lat, lon = 37.6, -122.1
    centre = TO_UTM(Point(lon, lat))
    building = centre.buffer(100)
    deg_lon_per_m = 1 / 88_300
    receptors = [
        {"name": "East school", "lat": lat, "lon": lon + 350 * deg_lon_per_m},  # 250 m from edge, 350 m from centre
        {"name": "West school", "lat": lat, "lon": lon - 350 * deg_lon_per_m},
        {"name": "Far school", "lat": lat, "lon": lon + 900 * deg_lon_per_m},
    ]
    c = sf.count_receptors(building, lat, lon, receptors, TO_UTM, [90.0], 305, 35)
    assert (c.radius, c.downwind, c.names) == (2, 1, ["East school", "West school"])


def test_funnel_log():
    log = sf.FunnelLog()
    log.record("L1", 5, "note")
    assert log.steps == [("L1", 5, "note")]


def test_top_n_never_double_books_a_feeder_or_bank():
    rows = [
        {"id": 1, "feeder_id": "A", "bank_id": "b1"},
        {"id": 2, "feeder_id": "A", "bank_id": "b1"},  # same feeder
        {"id": 3, "feeder_id": "B", "bank_id": "b1"},  # same bank
        {"id": 4, "feeder_id": "C", "bank_id": ""},
        {"id": 5, "feeder_id": "D", "bank_id": ""},  # unknown banks never block each other
        {"id": 6, "feeder_id": "E", "bank_id": "b2"},
    ]
    assert [r["id"] for r in sf.select_top_n(rows, 3)] == [1, 4, 5]
    assert [r["id"] for r in sf.select_top_n(rows, 10)] == [1, 4, 5, 6]


def test_unknown_bank_is_assumed_shared_within_a_substation():
    # Real case: SAN LEANDRO U 1115 has no bank record; SAN LEANDRO U 1103 next door does.
    rows = [
        {"id": 1, "feeder_id": "1115", "bank_id": "", "substation": "SAN LEANDRO U"},
        {"id": 2, "feeder_id": "1103", "bank_id": "b7", "substation": "SAN LEANDRO U"},
        {"id": 3, "feeder_id": "2101", "bank_id": "", "substation": "MONTAGUE"},
    ]
    assert [r["id"] for r in sf.select_top_n(rows, 5)] == [1, 3]


def test_fit_roof_ignores_slope_but_sees_steps():
    x, y = (a.ravel().astype(float) for a in np.meshgrid(np.arange(20), np.arange(20)))
    p95, p50, std = sf.fit_roof(x, y, 10 + 0.02 * x)
    assert std == pytest.approx(0.0, abs=1e-9) and p50 == pytest.approx(10.19, abs=0.02) and p95 > p50
    assert sf.fit_roof(x, y, np.where(x > 15, 12.0, 8.0))[2] > 0.5
    with pytest.raises(ValueError):
        sf.fit_roof(x[:2], y[:2], x[:2])


def test_projector_round_trip():
    poly = Polygon([(-122.1, 37.6), (-122.099, 37.6), (-122.099, 37.601), (-122.1, 37.601)])
    assert sf.projector(32610, 4326)(TO_UTM(poly)).equals_exact(poly, 1e-7)
