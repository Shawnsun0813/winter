"""Do the two keyed feeds deliver fresh readings? Writes one line per feed, plant and station, never a key."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

LIVE_CSV = "a1_live_feeds.csv"
DAYS_BACK = 5
COLUMNS = ["feed", "site_id", "station", "benchmark_sensor", "readings", "first_utc", "last_utc", "lowest", "highest", "unit", "warnings",
           "generated_at_utc", "source_attribution"]


def summarize(feed: str, site_id: str, readings: list[tuple[str, Any, float]], unit: str, used: dict[str, bool],
              warnings: list[str], stamp: dict[str, Any]) -> list[dict[str, Any]]:
    """readings = (station or satellite, time, value). A plant without readings still gets its line."""
    base = {"feed": feed, "site_id": site_id, "unit": unit, "warnings": "; ".join(warnings), **stamp}
    if not readings:
        return [{**base, "station": None, "benchmark_sensor": False, "readings": 0}]
    table = pd.DataFrame(readings, columns=["station", "time", "value"])
    return [{**base, "station": s, "benchmark_sensor": used.get(s, False), "readings": len(g), "first_utc": g.time.min(),
             "last_utc": g.time.max(), "lowest": g.value.min(), "highest": g.value.max()} for s, g in table.groupby("station")]


async def check_live(airnow: Any, firms: Any, sites: list[dict[str, Any]], out: Path, today: date, now: Any) -> pd.DataFrame:
    start, rows = today - timedelta(days=DAYS_BACK), []
    for site in (s for s in sites if s["so2"] and s["so2"]["source"] == "epa"):  # AirNow covers the United States only
        where = (site["site_id"], site["lat"], site["lon"], start, today)
        hours, _, problems = await airnow.fetch(*where)
        digits = site["so2"]["station"].replace("-", "")
        rows += summarize("AIRNOW_SO2", site["site_id"], [(h.station_id, h.event_time_utc, h.value) for h in hours],
                          hours[0].unit if hours else "", {h.station_id: h.station_id.endswith(digits) for h in hours}, problems,
                          {"generated_at_utc": now, "source_attribution": "US EPA AirNow API (preliminary data)"})
        fires, problems = await firms.fetch(*where, site["firms_region"])
        rows += summarize("FIRMS_VIIRS_NIGHT", site["site_id"], [(f.satellite, f.event_time_utc, f.frp_mw) for f in fires], "MW",
                          {f.satellite: site["viirs_isolates_unit"] for f in fires}, problems,
                          {"generated_at_utc": now, "source_attribution": "NASA FIRMS VIIRS 375 m active fire"})
    table = pd.DataFrame(rows, columns=COLUMNS)
    out.mkdir(exist_ok=True)
    table.to_csv(out / LIVE_CSV, index=False)
    return table
