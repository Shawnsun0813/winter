"""Distances and search boxes in UTM metres, so 180 m means 180 m in every city."""

from __future__ import annotations

import math
from functools import lru_cache

from pyproj import Transformer

DEFAULT_RADIUS_M = 180.0


def utm_epsg(lon: float, lat: float) -> int:
    """EPSG code of the UTM zone that contains the point."""
    if not (-180.0 <= lon <= 180.0 and -80.0 <= lat <= 84.0):
        raise ValueError(f"point outside UTM coverage: lon={lon}, lat={lat}")
    zone = min(int((lon + 180.0) // 6.0) + 1, 60)
    return (32600 if lat >= 0 else 32700) + zone


@lru_cache(maxsize=64)
def _transformers(epsg: int) -> tuple[Transformer, Transformer]:
    return (
        Transformer.from_crs(4326, epsg, always_xy=True),
        Transformer.from_crs(epsg, 4326, always_xy=True),
    )


def build_parcel_search_bbox(
    lon: float, lat: float, radius_m: float = DEFAULT_RADIUS_M
) -> tuple[float, float, float, float]:
    """WGS84 box (min_lon, min_lat, max_lon, max_lat) that covers the whole radius."""
    if radius_m <= 0:
        raise ValueError("radius_m must be positive")
    to_utm, to_wgs = _transformers(utm_epsg(lon, lat))
    x, y = to_utm.transform(lon, lat)
    corners = [to_wgs.transform(x + dx, y + dy) for dx in (-radius_m, radius_m) for dy in (-radius_m, radius_m)]
    lons, lats = zip(*corners)
    return min(lons), min(lats), max(lons), max(lats)


def distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Planar distance in the first point's UTM zone. Accurate at strip-center scale."""
    to_utm, _ = _transformers(utm_epsg(lon1, lat1))
    x1, y1 = to_utm.transform(lon1, lat1)
    x2, y2 = to_utm.transform(lon2, lat2)
    return math.hypot(x2 - x1, y2 - y1)


def is_point_within_radius_m(
    lon1: float, lat1: float, lon2: float, lat2: float, radius_m: float = DEFAULT_RADIUS_M
) -> bool:
    return distance_m(lon1, lat1, lon2, lat2) <= radius_m
