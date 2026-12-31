"""Deterministic geometry: metre buffers, SAR looks, cloud ring, plume bearings."""
from __future__ import annotations

import math

import numpy as np
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import MultiPolygon, Point, Polygon

WGS84 = CRS.from_epsg(4326)
DB_PER_NEPER_FACTOR = 4.3429448  # 10 / ln(10)
EARTH_RADIUS_KM = 6371.0088


def determine_utm_crs(lon: float, lat: float) -> CRS:
    """UTM zone CRS for a WGS84 point."""
    if not (-180.0 <= lon <= 180.0 and -80.0 <= lat <= 84.0):
        raise ValueError(f"({lon}, {lat}) is outside UTM coverage")
    zone = min(int((lon + 180.0) // 6.0) + 1, 60)
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)


def _to_utm_and_back(geom: Polygon | MultiPolygon | Point) -> tuple[Transformer, Transformer]:
    centre = geom.centroid
    utm = determine_utm_crs(centre.x, centre.y)
    return (
        Transformer.from_crs(WGS84, utm, always_xy=True),
        Transformer.from_crs(utm, WGS84, always_xy=True),
    )


def _project(transformer: Transformer, geom):
    return shapely.transform(geom, lambda xy: np.column_stack(transformer.transform(xy[:, 0], xy[:, 1])))


def buffer_point_meters(lon: float, lat: float, radius_m: float) -> Polygon:
    """Circle of radius_m around a WGS84 point, returned in WGS84."""
    if radius_m <= 0:
        raise ValueError("radius_m must be positive")
    point = Point(lon, lat)
    fwd, back = _to_utm_and_back(point)
    return _project(back, _project(fwd, point).buffer(radius_m))


def build_square_meters(lon: float, lat: float, side_m: float) -> Polygon:
    """North-aligned square of side_m centred on a WGS84 point, returned in WGS84."""
    if side_m <= 0:
        raise ValueError("side_m must be positive")
    point = Point(lon, lat)
    fwd, back = _to_utm_and_back(point)
    centre = _project(fwd, point)
    half = side_m / 2.0
    return _project(back, shapely.box(centre.x - half, centre.y - half, centre.x + half, centre.y + half))


def erode_geometry_meters(
    geom_wgs84: Polygon | MultiPolygon, erosion_m: float = 30.0
) -> tuple[Polygon | MultiPolygon, float]:
    """Shrink a polygon inward. Returns (eroded WGS84 polygon, net area in m2)."""
    if erosion_m < 0:
        raise ValueError("erosion_m must be >= 0")
    fwd, back = _to_utm_and_back(geom_wgs84)
    eroded = _project(fwd, geom_wgs84).buffer(-erosion_m)
    if eroded.is_empty:
        return Polygon(), 0.0
    return _project(back, eroded), float(eroded.area)


def compute_sar_polygon_enl_and_se_db(
    net_area_m2: float, cell_area_m2: float = 459.0, single_pixel_enl: float = 4.4
) -> tuple[float, float]:
    """Equivalent number of looks for a polygon mean, and its speckle error in dB."""
    if net_area_m2 <= 0 or cell_area_m2 <= 0 or single_pixel_enl <= 0:
        raise ValueError("areas and single_pixel_enl must be positive")
    enl = single_pixel_enl * (net_area_m2 / cell_area_m2)
    return enl, DB_PER_NEPER_FACTOR / math.sqrt(enl)


def build_annular_ring_meters(
    core_wgs84: Polygon | MultiPolygon, inner_m: float = 100.0, outer_m: float = 400.0
) -> Polygon:
    """Ring from inner_m to outer_m outside the core edge, used only for cloud checks."""
    if not 0 <= inner_m < outer_m:
        raise ValueError("need 0 <= inner_m < outer_m")
    fwd, back = _to_utm_and_back(core_wgs84)
    core = _project(fwd, core_wgs84)
    return _project(back, core.buffer(outer_m).difference(core.buffer(inner_m)))


def compute_forward_azimuth_deg(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Compass bearing [0, 360) from point 1 to point 2 on a sphere."""
    p1, p2, dlon = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return math.degrees(math.atan2(y, x)) % 360.0


def compute_distance_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Great-circle distance in km."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat, dlon = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def plume_offset_deg(plant_to_monitor_bearing_deg: float, met_wind_from_deg: float) -> float:
    """Angle [0, 180] between where the wind blows TO and the bearing to the monitor."""
    plume_to_deg = (met_wind_from_deg + 180.0) % 360.0
    return abs(((plume_to_deg - plant_to_monitor_bearing_deg + 180.0) % 360.0) - 180.0)


def is_monitor_downwind(
    plant_to_monitor_bearing_deg: float, met_wind_from_deg: float, half_cone_deg: float = 30.0
) -> bool:
    """True when the monitor sits inside the plume cone. Wind is meteorological (blows FROM)."""
    return plume_offset_deg(plant_to_monitor_bearing_deg, met_wind_from_deg) <= half_cone_deg
