import pytest

from reit_sno.spatial import build_parcel_search_bbox, distance_m, is_point_within_radius_m, utm_epsg

AUSTIN = (-97.8809, 30.2020)


def test_utm_zone_by_hemisphere_and_edge():
    assert utm_epsg(*AUSTIN) == 32614
    assert utm_epsg(-73.857, 40.824) == 32618
    assert utm_epsg(151.2, -33.9) == 32756
    assert utm_epsg(180.0, 10.0) == 32660


@pytest.mark.parametrize("lon,lat", [(200.0, 0.0), (0.0, 89.0)])
def test_utm_rejects_points_outside_coverage(lon, lat):
    with pytest.raises(ValueError):
        utm_epsg(lon, lat)


def test_bbox_half_width_is_the_radius_in_metres():
    lon, lat = AUSTIN
    west, south, east, north = build_parcel_search_bbox(lon, lat, 180.0)
    assert west < lon < east and south < lat < north
    assert distance_m(lon, lat, lon, north) == pytest.approx(180.0, abs=3.0)
    assert distance_m(lon, lat, east, lat) == pytest.approx(180.0, abs=3.0)


def test_bbox_rejects_non_positive_radius():
    with pytest.raises(ValueError):
        build_parcel_search_bbox(*AUSTIN, radius_m=0)


def test_radius_match_keeps_suites_and_drops_neighbours():
    lon, lat = AUSTIN
    assert is_point_within_radius_m(lon, lat, lon + 0.0010, lat)
    assert not is_point_within_radius_m(lon, lat, lon + 0.0030, lat)
