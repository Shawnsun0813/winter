"""Layers 1-3 physical funnel math: distances, areas, hard filters, wind cone, Top-N selection."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np
import shapely
from pyproj import Geod, Transformer
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

logger = logging.getLogger(__name__)

SQFT_PER_M2 = 10.76391
_GEOD = Geod(ellps="WGS84")


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return _GEOD.inv(lon1, lat1, lon2, lat2)[2] / 1000.0


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial compass bearing (0-360) from point 1 to point 2."""
    return _GEOD.inv(lon1, lat1, lon2, lat2)[0] % 360.0


def nearest_site(lat: float, lon: float, sites: Sequence[dict]) -> tuple[dict, float]:
    """Closest record (needs ``lat``/``lon`` keys) and its distance in km."""
    if not sites:
        raise ValueError("no sites supplied")
    return min(((s, distance_km(lat, lon, s["lat"], s["lon"])) for s in sites), key=lambda t: t[1])


def min_distance_km(lats: np.ndarray, lons: np.ndarray, sites: Sequence[dict]) -> np.ndarray:
    """Distance from many points to their closest site, vectorised."""
    n = len(lats)
    return np.min(
        [_GEOD.inv(np.full(n, s["lon"]), np.full(n, s["lat"]), lons, lats)[2] / 1000.0 for s in sites], axis=0
    )


def projector(epsg_from: int | str, epsg_to: int | str) -> Callable:
    """Reprojector for one geometry or an array of them (lon/lat order). Accepts EPSG codes or WKT."""
    fn = Transformer.from_crs(epsg_from, epsg_to, always_xy=True).transform
    return lambda geom: shapely.transform(geom, lambda c: np.column_stack(fn(c[:, 0], c[:, 1])))


def footprint_sqft(polygon_utm: BaseGeometry) -> float:
    return polygon_utm.area * SQFT_PER_M2


def in_range(value: float, minimum: float, maximum: float) -> bool:
    return minimum <= value <= maximum


def effective_load_hc_mw(section_mw: float, feeder_mw: float | None, bank_mw: float | None) -> float:
    """Deliverable load capacity = the tightest of line section, feeder and substation bank."""
    return min(v for v in (section_mw, feeder_mw, bank_mw) if v is not None)


class FeederIndex:
    """Nearest qualifying feeder section to a building, in projected metres."""

    def __init__(self, sections: Sequence[dict]):
        """Each section needs ``geometry_utm`` and ``load_hc_mw``."""
        self.sections = list(sections)
        self._tree = STRtree([s["geometry_utm"] for s in self.sections])

    def nearest(self, building_utm: BaseGeometry, max_distance_m: float) -> tuple[dict, float] | None:
        if not self.sections:
            return None
        idx = self._tree.query_nearest(building_utm, max_distance=max_distance_m)
        if len(idx) == 0:
            return None
        # Ties (e.g. a building straddling two lines): take the higher-capacity section, then lowest index.
        best = max((int(i) for i in idx), key=lambda i: (self.sections[i]["load_hc_mw"], -i))
        return self.sections[best], float(self.sections[best]["geometry_utm"].distance(building_utm))


def is_flood_excluded(zones: Iterable[str], excluded: Iterable[str]) -> bool:
    blocked = {z.upper() for z in excluded}
    return any(z.strip().upper() in blocked for z in zones)


def passes_height(ndsm_p95_m: float, minimum_m: float) -> bool:
    return ndsm_p95_m >= minimum_m


def prevailing_plume_bearings(
    wind_from_deg: Sequence[float], speed: Sequence[float], top_n: int = 2, min_speed: float = 1.0
) -> list[float]:
    """Bearings that plumes travel TOWARD, for the ``top_n`` most speed-weighted 22.5-degree wind sectors."""
    d, s = np.asarray(wind_from_deg, float), np.asarray(speed, float)
    ok = np.isfinite(d) & np.isfinite(s) & (s >= min_speed)
    if not ok.any():
        logger.warning("no usable wind observations; downwind cone unavailable")
        return []
    sector = np.round(d[ok] / 22.5).astype(int) % 16
    weight = np.bincount(sector, weights=s[ok], minlength=16)
    order = np.argsort(-weight, kind="stable")[:top_n]
    return [float((i * 22.5 + 180.0) % 360.0) for i in order if weight[i] > 0]


def in_downwind_cone(bearing: float, plume_bearings: Iterable[float], half_angle_deg: float) -> bool:
    return any(abs((bearing - p + 180.0) % 360.0 - 180.0) <= half_angle_deg for p in plume_bearings)


@dataclass
class ReceptorCount:
    radius: int = 0
    downwind: int = 0
    names: list[str] = field(default_factory=list)


def count_receptors(
    building_utm: BaseGeometry,
    lat: float,
    lon: float,
    receptors: Sequence[dict],
    to_utm: Callable,
    plume_bearings: Sequence[float],
    radius_m: float,
    half_angle_deg: float,
) -> ReceptorCount:
    """Receptors within ``radius_m`` of the building EDGE, and how many sit inside the downwind cone."""
    out = ReceptorCount()
    if not receptors:
        return out
    points = to_utm(shapely.points([[r["lon"], r["lat"]] for r in receptors]))
    for i in np.flatnonzero(shapely.distance(points, building_utm) <= radius_m):
        r = receptors[i]
        out.radius += 1
        out.names.append(r["name"])
        if in_downwind_cone(bearing_deg(lat, lon, r["lat"], r["lon"]), plume_bearings, half_angle_deg):
            out.downwind += 1
    return out


@dataclass
class FunnelLog:
    """Ordered survivor counts, written to DIAGNOSTICS.md."""

    steps: list[tuple[str, int, str]] = field(default_factory=list)

    def record(self, layer: str, count: int, note: str = "") -> None:
        self.steps.append((layer, count, note))
        logger.info("funnel %s: %d %s", layer, count, note)


def select_top_n(
    ranked: Sequence[dict], top_n: int, max_per_feeder: int = 1, max_per_bank: int = 1
) -> list[dict]:
    """Best-first pick; stops two sites from claiming the same feeder or substation-bank megawatts.

    When a site's bank is unknown, every site on the same substation is assumed to share it.
    """

    def may_share_bank(a: dict, b: dict) -> bool:
        if a.get("bank_id") and b.get("bank_id"):
            return a["bank_id"] == b["bank_id"]
        return bool(a.get("substation")) and a.get("substation") == b.get("substation")

    picked: list[dict] = []
    for row in ranked:
        if sum(p["feeder_id"] == row["feeder_id"] for p in picked) >= max_per_feeder:
            continue
        if sum(may_share_bank(p, row) for p in picked) >= max_per_bank:
            continue
        picked.append(row)
        if len(picked) == top_n:
            break
    return picked


def fit_roof(x: np.ndarray, y: np.ndarray, height: np.ndarray) -> tuple[float, float, float]:
    """(p95, p50, residual std about the best-fit roof plane) of above-ground heights in metres."""
    if len(height) < 3:
        raise ValueError("need at least 3 roof points")
    a = np.column_stack([x - x.mean(), y - y.mean(), np.ones_like(height)])
    resid = height - a @ np.linalg.lstsq(a, height, rcond=None)[0]
    p95, p50 = np.percentile(height, [95, 50])
    return float(p95), float(p50), float(math.sqrt(np.mean(resid**2)))
