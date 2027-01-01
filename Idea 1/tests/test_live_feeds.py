"""The live check lists what each feed delivered, including plants where nothing came back."""
from datetime import date, datetime, timezone
from types import SimpleNamespace as Obj

import pandas as pd

from orbital_cli.live_feeds import LIVE_CSV, check_live

T = lambda hour: datetime(2026, 12, 30, hour, tzinfo=timezone.utc)


def site(name, source="epa"):
    return {"site_id": name, "lat": 1.0, "lon": 2.0, "so2": {"source": source, "station": "04-007-0011"},
            "firms_region": "USA", "viirs_isolates_unit": True}


async def test_each_plant_and_station_gets_a_line(tmp_path):
    async def airnow(site_id, lat, lon, start, end):
        assert (start, end) == (date(2026, 12, 26), date(2026, 12, 31))
        hours = [Obj(station_id=s, event_time_utc=T(h), value=v, unit="ppb") for s, h, v in
                 (("840040070011", 1, 2.0), ("840040070011", 5, 9.0), ("040070013", 2, 0.5))]
        return (hours, True, []) if site_id == "MIAMI" else ([], False, ["airnow_no_so2_monitor_reporting_nearby"])

    async def firms(site_id, lat, lon, start, end, region):
        return ([Obj(satellite="N20", event_time_utc=T(9), frp_mw=7.0)] if site_id == "MIAMI" else []), []

    sites = [site("MIAMI"), site("BURNS"), site("HUELVA", "eea"), {**site("GRESIK"), "so2": None}]
    await check_live(Obj(fetch=airnow), Obj(fetch=firms), sites, tmp_path / "d", date(2026, 12, 31), T(20))
    table = pd.read_csv(tmp_path / "d" / LIVE_CSV)
    assert set(table.site_id) == {"MIAMI", "BURNS"}  # AirNow covers the United States only
    so2 = table[(table.feed == "AIRNOW_SO2") & (table.site_id == "MIAMI")].sort_values("readings")
    assert so2.readings.tolist() == [1, 2] and so2.benchmark_sensor.tolist() == [False, True] and so2.highest.max() == 9.0
    empty = table[table.site_id == "BURNS"]
    assert empty.readings.tolist() == [0, 0] and "no_so2_monitor" in empty.warnings.iloc[0]
