"""Deterministic A2 engine: two separate series that are never combined.

Flow:  Boeing test flights and airline delivery departures per sampled day (ADS-B, from 2023-11-19).
Stock: Sentinel-1 radar brightness of each apron, scored against its own orbit history (from 2017-01-01).

No network, no files, no LLM. Every threshold arrives through A2Params (YAML).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from orbital_core.geometry import DB_PER_NEPER_FACTOR, compute_distance_km
from orbital_core.models import AdsbDailyFlow, LowMidHighRange, SarPassZScore, SensorObservationBase

BOEING_CALLSIGN = re.compile(r"BOE\d")
AIRLINE_CALLSIGN = re.compile(r"[A-Z]{3}\d")


# ---- parameters (loaded from config/engine_params.yaml, section a2) ---------
class _Params(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class Region(_Params):
    lat: float
    lon: float
    radius_km: float


class AdsbParams(_Params):
    archive_start: date
    low_height_ft: float
    publication_latency_hours: float
    region: Region
    flight_gap_minutes: float
    delivery_min_km: float
    new_build_types: frozenset[str]
    regular_operators: frozenset[str]
    min_detection_share: float
    rolling_days: int


class SarParams(_Params):
    archive_start: date
    min_enl: float
    min_valid_share: float
    min_history_passes: int


class DryGateParams(_Params):
    hours_before: int
    max_precip_mm: float
    max_snowfall_cm: float
    max_snow_depth_m: float
    min_temp_c: float


class A2Params(_Params):
    adsb: AdsbParams
    sar: SarParams
    dry_gate: DryGateParams


class Hub(_Params):
    site_id: str
    lat: float
    lon: float
    elevation_ft: float
    field_radius_km: float


# ---- flow: ADS-B ------------------------------------------------------------
class Sighting(BaseModel):
    model_config = ConfigDict(frozen=True)
    time_utc: datetime
    hex: int
    callsign: str = ""
    lat: float
    lon: float
    alt_ft: float
    on_ground: bool
    aircraft_type: str = ""


class Flight(BaseModel):
    """Consecutive sightings of one aircraft, with the first hub it was seen at, if any."""

    kind: Literal["TEST", "DELIVERY"]
    hex: int
    callsign: str
    aircraft_type: str
    first_seen_utc: datetime
    hub: str | None


def hub_at(s: Sighting, hubs: Sequence[Hub], low_height_ft: float) -> str | None:
    """The hub whose field the aircraft is on, or just above. None when it is simply flying past."""
    for hub in hubs:
        low = s.on_ground or s.alt_ft <= hub.elevation_ft + low_height_ft
        if low and compute_distance_km(s.lon, s.lat, hub.lon, hub.lat) <= hub.field_radius_km:
            return hub.site_id
    return None


def split_flights(sightings: Iterable[Sighting], gap_minutes: float) -> list[list[Sighting]]:
    """Group one day of sightings by aircraft. A long silence starts a new flight."""
    by_aircraft: dict[int, list[Sighting]] = defaultdict(list)
    for s in sorted(sightings, key=lambda s: s.time_utc):
        by_aircraft[s.hex].append(s)
    flights = []
    for track in by_aircraft.values():
        current = [track[0]]
        for s in track[1:]:
            if s.time_utc - current[-1].time_utc > timedelta(minutes=gap_minutes):
                flights.append(current)
                current = []
            current.append(s)
        flights.append(current)
    return flights


def classify_flights(sightings: Iterable[Sighting], hubs: Sequence[Hub], p: AdsbParams) -> list[Flight]:
    """TEST: Boeing callsign seen in the air over the Northwest.

    DELIVERY: a new-build Boeing type under an airline callsign, seen at a hub and later far away. Airlines that
    serve these fields routinely are left out.
    """
    out = []
    for track in split_flights(sightings, p.flight_gap_minutes):
        sign = next((s.callsign for s in track if s.callsign), "")
        at = [(i, hub_at(s, hubs, p.low_height_ft)) for i, s in enumerate(track)]
        first = next(((i, hub) for i, hub in at if hub), None)
        kind = None
        if BOEING_CALLSIGN.match(sign):
            region = p.region
            local = any(
                not s.on_ground and compute_distance_km(s.lon, s.lat, region.lon, region.lat) <= region.radius_km for s in track
            )
            kind = "TEST" if local else None
        elif first and AIRLINE_CALLSIGN.match(sign) and sign[:3] not in p.regular_operators and track[0].aircraft_type in p.new_build_types:
            start = track[first[0]]
            away = max(compute_distance_km(s.lon, s.lat, start.lon, start.lat) for s in track[first[0]:])
            kind = "DELIVERY" if away >= p.delivery_min_km else None
        if kind:
            out.append(Flight(kind=kind, hex=track[0].hex, callsign=sign, aircraft_type=track[0].aircraft_type,
                              first_seen_utc=track[0].time_utc, hub=first[1] if first else None))
    return out


def daily_flows(
    flights_by_day: Mapping[date, Sequence[Flight]],
    warnings_by_day: Mapping[date, list[str]],
    hubs: Sequence[Hub],
    p: AdsbParams,
    source_attribution: str,
) -> list[AdsbDailyFlow]:
    """One row per hub and sampled day, using only what was known by then.

    A half-hourly look often misses the moment an aircraft is on the field, so the origin of many flights is unknown.
      Test flights: low = seen at this hub. high = low + every flight of unknown origin.
                    mid = low + this hub's past share of the unknown ones.
      Deliveries:   low = seen leaving. mid = low / d and high = (low + 1) / d, where d is the share of test flights
                    so far that were caught at any hub.
    """
    seen_at = {h.site_id: 0 for h in hubs}
    total = 0
    out = []
    for day in sorted(flights_by_day):
        flights = flights_by_day[day]
        tests = [f for f in flights if f.kind == "TEST"]
        unknown = sum(f.hub is None for f in tests)
        for f in tests:
            total += 1
            if f.hub:
                seen_at[f.hub] += 1
        caught = sum(seen_at.values())
        share = max(p.min_detection_share, (caught + 1) / (total + 2))
        event = datetime.combine(day, time(23, 59, 59), tzinfo=timezone.utc)
        for hub in hubs:
            here = sum(f.hub == hub.site_id for f in tests)
            hub_share = (seen_at[hub.site_id] + 1) / (caught + len(hubs))
            left = sum(f.kind == "DELIVERY" and f.hub == hub.site_id for f in flights)
            out.append(
                AdsbDailyFlow(
                    site_id=hub.site_id, event_time_utc=event,
                    knowledge_time_utc=event + timedelta(hours=p.publication_latency_hours),
                    source_attribution=source_attribution, warnings=list(warnings_by_day.get(day, [])), flight_date=day,
                    test_flights=LowMidHighRange(low=here, mid=here + unknown * hub_share, high=here + unknown),
                    delivery_departures=LowMidHighRange(low=left, mid=left / share, high=(left + 1) / share),
                )
            )
    return out


def rolling_total(flows: Sequence[AdsbDailyFlow], measure: Literal["test_flights", "delivery_departures"], days: int) -> dict[date, float]:
    """Average middle estimate per sampled day over the trailing window, all hubs added together."""
    per_day: dict[date, float] = defaultdict(float)
    for f in flows:
        per_day[f.flight_date] += getattr(f, measure).mid
    return {
        d: float(np.mean([v for e, v in per_day.items() if d - timedelta(days=days) < e <= d])) for d in sorted(per_day)
    }


# ---- stock: Sentinel-1 radar -------------------------------------------------
class SarReading(SensorObservationBase):
    """Mean linear backscatter of one apron on one pass, before any scoring."""

    item_id: str
    platform: str
    orbit_state: Literal["ascending", "descending"]
    relative_orbit: int
    enl: float = Field(gt=0.0)
    speckle_se_db: float = Field(ge=0.0)
    valid_share: float = Field(ge=0.0, le=1.0)
    gamma0_vv_linear: float | None = None


class WeatherHour(BaseModel):
    model_config = ConfigDict(frozen=True)
    precip_mm: float
    snowfall_cm: float
    snow_depth_m: float
    temp_c: float


def mean_linear_power(gamma0: np.ndarray, mask: np.ndarray, nodata: float) -> tuple[float | None, float]:
    """(mean linear power, share of usable pixels). Averaging decibels instead would bias the mean low."""
    inside = gamma0[mask].astype("float64")
    good = inside[np.isfinite(inside) & (inside != nodata) & (inside > 0)]
    share = good.size / inside.size if inside.size else 0.0
    return (float(good.mean()) if good.size else None), share


def to_db(linear: float) -> float:
    return DB_PER_NEPER_FACTOR * math.log(linear)


def is_dry(pass_time: datetime, weather: Mapping[datetime, WeatherHour], p: DryGateParams) -> bool | None:
    """True when the hours up to the pass were dry, snow-free and above freezing. None = weather unknown."""
    last = pass_time.replace(minute=0, second=0, microsecond=0)
    hours = [weather.get(last - timedelta(hours=i)) for i in range(p.hours_before)]
    if any(h is None for h in hours):
        return None
    return (
        sum(h.precip_mm for h in hours) <= p.max_precip_mm
        and sum(h.snowfall_cm for h in hours) <= p.max_snowfall_cm
        and max(h.snow_depth_m for h in hours) <= p.max_snow_depth_m
        and hours[0].temp_c >= p.min_temp_c
    )


def score_passes(
    readings: Iterable[SarReading], weather: Mapping[datetime, WeatherHour], sar: SarParams, gate: DryGateParams
) -> list[SarPassZScore]:
    """Dry passes only, each compared with earlier dry passes from the same site, direction and orbit track.

    Point in time: a pass is scored only against passes already published when it became known.
    """
    usable = [
        r for r in readings
        if r.is_valid and r.gamma0_vv_linear is not None and r.enl >= sar.min_enl
        and r.valid_share >= sar.min_valid_share and is_dry(r.event_time_utc, weather, gate)
    ]
    history: dict[tuple[str, str, int], list[tuple[datetime, float]]] = defaultdict(list)
    out = []
    for r in sorted(usable, key=lambda r: r.event_time_utc):
        db = to_db(r.gamma0_vv_linear)
        past = history[(r.site_id, r.orbit_state, r.relative_orbit)]
        known = [value for when, value in past if when <= r.knowledge_time_utc]
        z = None
        if len(known) >= sar.min_history_passes:
            spread = max(float(np.std(known, ddof=1)), r.speckle_se_db)
            mid, half = (db - float(np.mean(known))) / spread, r.speckle_se_db / spread
            z = LowMidHighRange(low=mid - half, mid=mid, high=mid + half)
        past.append((r.knowledge_time_utc, db))
        out.append(
            SarPassZScore(
                **r.model_dump(include={"site_id", "event_time_utc", "knowledge_time_utc", "source_attribution", "orbit_state", "relative_orbit", "enl"}),
                gamma0_vv_db=LowMidHighRange(low=db - r.speckle_se_db, mid=db, high=db + r.speckle_se_db), z_score=z,
            )
        )
    return out


def trailing_median(passes: Sequence[SarPassZScore], days: int) -> dict[date, float]:
    """Median Z-score of one site over the trailing window. Orbits can be pooled because each has its own baseline."""
    scored = [(p.event_time_utc.date(), p.z_score.mid) for p in passes if p.z_score]
    return {
        d: float(np.median([z for e, z in scored if d - timedelta(days=days) < e <= d])) for d in sorted({d for d, _ in scored})
    }
