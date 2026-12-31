"""A2 tearsheet at 300 DPI: flights on top, radar underneath. Two separate series, no combined score."""
from __future__ import annotations

import textwrap
from datetime import date, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from orbital_core.models import DualSeriesA2Output

INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, GREEN = "#257de0", "#f47230", "#00b894"
CREDIT = "Drafted by Claude (Anthropic), based on the direction of Shixuan Sun."
SOURCES = (
    "Sources: adsb.lol flight archive (ODbL); aircraft types from the Mictronics database via tar1090-db; modified Copernicus "
    "Sentinel-1 data, RTC by Catalyst via Microsoft Planetary Computer (CC BY 4.0); Open-Meteo ERA5 (CC BY 4.0); USDA NAIP; "
    "OpenStreetMap contributors (ODbL)."
)


def _style(ax) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=MUTED, length=0, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _flow_panel(ax, flows: list, rolling: dict, events: list[dict]) -> None:
    per_day: dict[date, float] = {}
    seen: dict[date, float] = {}
    for f in flows:
        per_day[f.flight_date] = per_day.get(f.flight_date, 0.0) + f.test_flights.mid
        seen[f.flight_date] = seen.get(f.flight_date, 0.0) + f.delivery_departures.low
    top = max(per_day.values()) * 1.2
    ax.scatter(list(per_day), list(per_day.values()), s=14, color=BLUE, alpha=0.35, linewidth=0)
    ax.plot(list(rolling), list(rolling.values()), color=BLUE, linewidth=1.8)
    delivered = [d for d, n in seen.items() if n]
    ax.scatter(delivered, [-0.07 * top] * len(delivered), marker="^", s=42, color=ORANGE, edgecolor="white", linewidth=0.6, clip_on=False)
    ax.set_ylim(-0.12 * top, top)
    ax.set_yticks([0, 5, 10, 15])
    ax.set_xlim(min(per_day) - timedelta(days=8), max(per_day) + timedelta(days=8))
    for i, event in enumerate(events):
        when = date.fromisoformat(event["date"])
        ax.axvline(when, color=INK, linewidth=1, linestyle=(0, (3, 2)))
        ax.annotate(event["label"], (when, top * 0.98), xytext=(-4 if i == 0 else 4, 0), textcoords="offset points",
                    ha="right" if i == 0 else "left", va="top", fontsize=8.5, color=INK)
    _style(ax)
    locator = mdates.MonthLocator(bymonth=(1, 4, 7, 10))
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, show_offset=False))


def _stock_panel(ax, passes: list, trend: dict, name: str, note: str, limit: float) -> None:
    clip = lambda v: max(-limit, min(limit, v))
    ax.scatter([p.event_time_utc.date() for p in passes], [clip(p.z_score.mid) for p in passes], s=7, color=GREEN, alpha=0.3, linewidth=0)
    ax.plot(list(trend), [clip(v) for v in trend.values()], color=GREEN, linewidth=1.8)
    ax.axhline(0, color=AXIS, linewidth=1)
    ax.set_ylim(-limit, limit)
    ax.set_yticks([-5, 0, 5])
    ax.set_title(name, loc="left", fontsize=10, color=INK, fontweight="bold")
    ax.text(1, 1.03, note, transform=ax.transAxes, ha="right", va="bottom", fontsize=8.5, color=MUTED)
    _style(ax)


def plot_dual_series(result: DualSeriesA2Output, rolling: dict, trends: dict, sites: dict, events: list[dict], path: Path) -> None:
    scored = {s: [p for p in result.sar_stock_series if p.site_id == s and p.z_score] for s in trends}
    start, end = date(2017, 1, 1), max(f.flight_date for f in result.adsb_flow_series)
    fig = plt.figure(figsize=(14, 15), facecolor="white")
    outer = fig.add_gridspec(2, 1, height_ratios=[1, 2.1], hspace=0.24, left=0.055, right=0.98, top=0.865, bottom=0.08)
    top = fig.add_subplot(outer[0])
    _flow_panel(top, result.adsb_flow_series, rolling, events)
    grid = outer[1].subgridspec(len(scored), 1, hspace=0.42)
    axes = []
    for i, (site, passes) in enumerate(scored.items()):
        ax = fig.add_subplot(grid[i])
        _stock_panel(ax, passes, trends[site], sites[site]["name"], sites[site].get("chart_note", ""), 6.0)
        axes.append(ax)
    for ax in axes:
        ax.set_xlim(start, end + timedelta(days=20))
        ax.xaxis.set_major_locator(mdates.YearLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    fig.suptitle("Boeing flights and parked stock: two separate signals, never combined", x=0.055, y=0.977, ha="left", fontsize=16,
                 fontweight="bold", color=INK)
    fig.text(0.055, 0.937, "Flights per day over Boeing's Seattle-area and Moses Lake fields", fontsize=12, fontweight="bold", color=INK)
    fig.text(0.055, 0.918, "Estimated from half-hourly looks on one day in five, since the open archive began on 19 November 2023. Deliveries are the few actually seen, not a total.", fontsize=9.5, color=MUTED)
    fig.legend(handles=[Line2D([], [], color=BLUE, linewidth=2, label="Test flights per day, 14-day average"),
                        Line2D([], [], color=BLUE, alpha=0.4, marker="o", linestyle="", markersize=5, label="One sampled day"),
                        Line2D([], [], color=ORANGE, marker="^", linestyle="", markersize=7, label="Day with a delivery seen leaving")],
               loc="upper left", bbox_to_anchor=(0.047, 0.913), ncol=3, frameon=False, fontsize=9.5, labelcolor=MUTED)
    box = axes[0].get_position()
    fig.text(0.055, box.y1 + 0.045, "Radar brightness of each parking area, against its own past", fontsize=12, fontweight="bold", color=INK)
    fig.text(0.055, box.y1 + 0.027, "Z-score per dry Sentinel-1 pass, same orbit only. Above 0 = brighter than usual, which can mean more metal parked. "
             "Dots are passes, lines are 90-day medians.", fontsize=9.5, color=MUTED)
    fig.text(0.055, 0.018, "\n".join(textwrap.wrap(SOURCES, 190)) + "\n" + CREDIT, fontsize=7.5, color=MUTED, va="bottom")
    fig.savefig(path, dpi=300)
    plt.close(fig)
