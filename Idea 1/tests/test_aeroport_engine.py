"""A2 engine maths, checked against hand-computed values. Flights and radar never touch."""
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
import yaml
from pydantic import ValidationError

from aeroport_sar import engine as e
from orbital_core.models import DualSeriesA2Output

CONFIG = yaml.safe_load(Path("config/engine_params.yaml").read_text(encoding="utf-8"))["a2"]
P = e.A2Params(**CONFIG)
SITES = yaml.safe_load(Path("config/a2_aprons.yaml").read_text(encoding="utf-8"))["sites"]
HUBS = [e.Hub(**s) for s in SITES if s["adsb_flow"]]
KBFI, KRNT, KPAE = "BA_BOEING_FIELD", "BA_RENTON_RAMP", "BA_PAINE_FIELD_EVERETT"
WHERE = {h.site_id: (h.lat, h.lon) for h in HUBS}
DAY = date(2025, 6, 10)
SRC = "unit-test"


def seen(hhmm, where, alt=10000, sign="BOE101", hex_=1, ground=False, kind="B38M"):
    lat, lon = WHERE.get(where, where) if isinstance(where, str) else where
    when = datetime(2025, 6, 10, hhmm // 100, hhmm % 100, tzinfo=timezone.utc)
    return e.Sighting(time_utc=when, hex=hex_, callsign=sign, lat=lat, lon=lon, alt_ft=alt, on_ground=ground, aircraft_type=kind)


# ---- flights ----------------------------------------------------------------
def test_hub_needs_the_field_not_just_the_area():
    low = P.adsb.low_height_ft
    assert e.hub_at(seen(1700, KRNT, ground=True, alt=0), HUBS, low) == KRNT
    assert e.hub_at(seen(1700, KBFI, alt=700), HUBS, low) == KBFI
    assert e.hub_at(seen(1700, KBFI, alt=1800), HUBS, low) is None  # Seattle arrivals cross this high
    assert e.hub_at(seen(1700, (40.0, -100.0), ground=True), HUBS, low) is None


def test_long_silence_starts_a_new_flight():
    track = [seen(1500, KRNT), seen(1530, KRNT), seen(1900, KRNT), seen(1500, KPAE, hex_=2)]
    assert sorted(len(f) for f in e.split_flights(track, P.adsb.flight_gap_minutes)) == [1, 1, 2]


def test_flights_are_sorted_into_tests_and_deliveries():
    over_moses, montana, texas = (47.2, -119.0), (46.9, -110.0), (32.9, -97.0)
    sightings = [
        seen(1700, KRNT, ground=True, sign=""), seen(1730, over_moses),  # test, origin known, callsign appears later
        seen(1800, over_moses, hex_=2, sign="BOE7"),  # test, origin unknown
        seen(1800, texas, hex_=3, sign="BOE9"),  # Boeing flight elsewhere
        seen(1700, KBFI, ground=True, hex_=4, sign="THY6"), seen(1800, montana, hex_=4, sign="THY6"),  # delivery
        seen(1700, KBFI, ground=True, hex_=5, sign="UPS12"), seen(1800, montana, hex_=5, sign="UPS12"),  # routine cargo
        seen(1700, KBFI, ground=True, hex_=6, sign="THY8"),  # never seen leaving
        seen(1700, KBFI, ground=True, hex_=7, sign="EJA5", kind=""), seen(1800, montana, hex_=7, sign="EJA5", kind=""),  # small jet
        seen(1700, KBFI, ground=True, hex_=8, sign="", kind=""),
    ]
    flights = {f.hex: f for f in e.classify_flights(sightings, HUBS, P.adsb)}
    assert {h: (f.kind, f.hub) for h, f in flights.items()} == {1: ("TEST", KRNT), 2: ("TEST", None), 4: ("DELIVERY", KBFI)}
    assert flights[1].callsign == "BOE101"


def test_daily_flow_ranges_carry_the_unknown_origins():
    flight = lambda kind, hub: e.Flight(kind=kind, hex=1, callsign="X", aircraft_type="B38M",
                                        first_seen_utc=datetime(2025, 6, 10, tzinfo=timezone.utc), hub=hub)
    flights = {DAY: [flight("TEST", KRNT), flight("TEST", None), flight("TEST", None), flight("DELIVERY", KBFI)],
               DAY + timedelta(days=5): []}
    rows = e.daily_flows(flights, {DAY: ["partial_day"]}, HUBS, P.adsb, SRC)
    assert len(rows) == 2 * len(HUBS)
    first = {r.site_id: r for r in rows if r.flight_date == DAY}
    renton, seattle = first[KRNT], first[KBFI]
    # One of three test flights caught at a hub. Renton share of unknowns = (1 + 1) / (1 + 4).
    assert (renton.test_flights.low, renton.test_flights.high) == (1, 3)
    assert renton.test_flights.mid == pytest.approx(1 + 2 * 0.4)
    assert sum(r.test_flights.mid for r in first.values()) == pytest.approx(3)
    caught = (1 + 1) / (3 + 2)
    assert (seattle.delivery_departures.low, seattle.delivery_departures.mid) == (1, pytest.approx(1 / caught))
    assert seattle.delivery_departures.high == pytest.approx(2 / caught)
    assert renton.warnings == ["partial_day"] and renton.knowledge_time_utc - renton.event_time_utc == timedelta(hours=24)
    rolling = e.rolling_total(rows, "test_flights", 14)
    assert rolling == {DAY: pytest.approx(3), DAY + timedelta(days=5): pytest.approx(1.5)}
    assert e.rolling_total(rows, "test_flights", 3)[DAY + timedelta(days=5)] == 0


# ---- radar ------------------------------------------------------------------
def test_power_is_averaged_before_decibels():
    gamma = np.array([[1.0, 0.01], [-32768.0, 5.0]])
    mask = np.array([[True, True], [True, False]])
    mean, share = e.mean_linear_power(gamma, mask, -32768.0)
    assert mean == pytest.approx(0.505) and share == pytest.approx(2 / 3)
    assert e.to_db(mean) == pytest.approx(10 * math.log10(0.505), abs=1e-6)
    assert e.to_db(mean) == pytest.approx(-2.97, abs=0.01)  # averaging the decibel values would give -10
    assert e.mean_linear_power(gamma, np.zeros((2, 2), bool), -32768.0) == (None, 0.0)


T0 = datetime(2025, 1, 1, 14, 20, tzinfo=timezone.utc)


def dry_hours(when, **changes):
    base = dict(precip_mm=0.0, snowfall_cm=0.0, snow_depth_m=0.0, temp_c=10.0) | changes
    top = when.replace(minute=0)
    return {top - timedelta(hours=i): e.WeatherHour(**base) for i in range(P.dry_gate.hours_before)}


@pytest.mark.parametrize("changes,expected", [({}, True), ({"precip_mm": 0.08}, True), ({"precip_mm": 0.1}, False), ({"snowfall_cm": 0.1}, False),
                                              ({"snow_depth_m": 0.02}, False), ({"temp_c": 0.5}, False)])
def test_dry_gate(changes, expected):
    assert e.is_dry(T0, dry_hours(T0, **changes), P.dry_gate) is expected


def test_dry_gate_without_weather_is_unknown():
    assert e.is_dry(T0, {}, P.dry_gate) is None


def reading(i, linear, orbit=115, enl=1600.0, share=1.0, lag=timedelta(hours=24)):
    when = T0 + timedelta(days=12 * i)
    return e.SarReading(site_id="S", item_id=str(i), platform="s1", orbit_state="descending", relative_orbit=orbit, event_time_utc=when,
                        knowledge_time_utc=when + lag, source_attribution=SRC, enl=enl, speckle_se_db=0.1, valid_share=share,
                        gamma0_vv_linear=linear, is_valid=linear is not None)


def test_z_score_uses_only_the_past_of_the_same_orbit():
    n = P.sar.min_history_passes
    db = [(-10.0, -12.0)[i % 2] for i in range(n)] + [-8.0]
    rows = [reading(i, 10 ** (v / 10)) for i, v in enumerate(db)]
    rows += [reading(n + 1, 10.0, orbit=64), reading(n + 2, None), reading(n + 3, 0.1, enl=100.0), reading(n + 4, 0.1, share=0.5), reading(n + 5, 0.1)]
    weather = {k: v for r in rows[:-1] for k, v in dry_hours(r.event_time_utc).items()} | dry_hours(rows[-1].event_time_utc, precip_mm=2.0)
    out = e.score_passes(rows, weather, P.sar, P.dry_gate)
    assert len(out) == n + 2  # unreadable, too small, half covered and rainy passes are dropped
    assert all(p.z_score is None for p in out[:n]) and out[-1].relative_orbit == 64 and out[-1].z_score is None
    sd = np.std(db[:n], ddof=1)
    got = out[n]
    assert got.z_score.mid == pytest.approx((-8.0 - -11.0) / sd) and got.z_score.high - got.z_score.mid == pytest.approx(0.1 / sd)
    assert got.gamma0_vv_db.mid == pytest.approx(-8.0) and got.gamma0_vv_db.low == pytest.approx(-8.1)
    # A later pass can never change an earlier score.
    assert e.score_passes(rows[: n + 1], weather, P.sar, P.dry_gate)[n].z_score == got.z_score
    assert e.trailing_median(out, 90) == {got.event_time_utc.date(): pytest.approx(got.z_score.mid)}


def test_passes_published_late_are_not_used_early():
    n = P.sar.min_history_passes
    late = [reading(i, 0.1, lag=timedelta(days=4000)) for i in range(n)]
    rows = late + [reading(n, 0.2)]
    weather = {k: v for r in rows for k, v in dry_hours(r.event_time_utc).items()}
    assert e.score_passes(rows, weather, P.sar, P.dry_gate)[-1].z_score is None


# ---- separation (CONSTITUTION, SPEC criterion 4) ------------------------------
def test_there_is_no_place_for_a_combined_score():
    assert set(DualSeriesA2Output.model_fields) == {"adsb_flow_series", "sar_stock_series"}
    with pytest.raises(ValidationError):
        DualSeriesA2Output(adsb_flow_series=[], sar_stock_series=[], hybrid_index=[])


def test_a2_code_never_imports_a1():
    for path in list(Path("src/aeroport_sar").rglob("*.py")) + [Path("src/orbital_cli/a2.py")]:
        assert "pyrosmelt" not in path.read_text(encoding="utf-8"), path
