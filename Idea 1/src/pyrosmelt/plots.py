"""A1 charts at 300 DPI: benchmark curves and the 50-plant observability matrix."""
from __future__ import annotations

import textwrap
from datetime import timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, BAND, ORANGE = "#257de0", "#cce3fd", "#f47230"
TIER_COLORS = {"TIER_1_SWIR_CLEAR": BLUE, "TIER_2_SO2_AUGMENTED": ORANGE, "TIER_3_DARK_ENCLOSED_BLINDSPOT": "#00b894"}
TIER_NAMES = {
    "TIER_1_SWIR_CLEAR": "Tier 1, plant-complex heat visible",
    "TIER_2_SO2_AUGMENTED": "Tier 2, no clear heat but a public SO2 monitor within 10 km",
    "TIER_3_DARK_ENCLOSED_BLINDSPOT": "Tier 3, blind spot",
}
CREDIT = "Drafted by Claude (Anthropic), based on the direction of Shixuan Sun."
SOURCES = (
    "Sources: modified Copernicus Sentinel-2 data via Element84 Earth Search; NASA FIRMS; US EPA AQS; EEA; "
    "NOAA ASOS via IEM; Open-Meteo; company and state notices; Global Energy Monitor (CC BY 4.0); USGS OFR 03-075; OpenStreetMap contributors."
)


def _style(ax) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=MUTED, length=0, labelsize=8)
    ax.set_axisbelow(True)


def _site_panel(ax, result, wide: bool) -> None:
    days = [d.day for d in result.daily]
    ax.fill_between(days, [d.utilization.low for d in result.daily], [d.utilization.high for d in result.daily],
                    color=BAND, linewidth=0, step="mid")
    ax.plot(days, [d.utilization.mid for d in result.daily], color=BLUE, linewidth=2, drawstyle="steps-mid")
    clear = [p for p in result.passes if p.is_clear]
    hot = [p for p in clear if p.hot_pixel_count > 0]
    dark = [p for p in clear if p.hot_pixel_count == 0]
    ax.scatter([p.event_time_utc.date() for p in hot], [1.12] * len(hot), s=34, color=ORANGE, edgecolor="white", linewidth=0.8, zorder=3)
    ax.scatter([p.event_time_utc.date() for p in dark], [1.12] * len(dark), s=30, facecolor="white", edgecolor=MUTED, linewidth=1.2, zorder=3)
    notice = [d for d in result.daily if d.statutory_anchor_flag]
    ax.scatter([d.day for d in notice], [d.z_mean for d in notice], s=70, marker="v", color=INK, edgecolor="white", linewidth=0.8,
               zorder=4, clip_on=False)
    _style(ax)
    ax.set_ylim(-0.03, 1.62)
    ax.set_yticks([0, 0.5, 1.0])
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    pad = timedelta(days=max(1, len(days) // 60))
    ax.set_xlim(days[0] - pad, days[-1] + pad)
    locator = mdates.AutoDateLocator(minticks=3, maxticks=9 if wide else 5)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, show_offset=False))
    site = result.site
    window = site["window"]
    ax.set_title(f"{site['name']}\n" + ("\n" if site.get("chart_note") and not wide else ""), loc="left", fontsize=11 if wide else 9.5, color=INK, fontweight="bold")
    summary = f"{window['start']} to {window['end']}  |  {len(clear)} clear of {sum(p.is_valid for p in result.passes)} passes, {len(hot)} hot"
    note = site.get("chart_note", "")
    ax.text(0, 1.02, f"{summary}  |  {note}" if note and wide else f"{summary}\n{note}" if note else summary,
            transform=ax.transAxes, fontsize=8, color=MUTED, va="bottom")
    span = (days[-1] - days[0]).days
    for event in site["events"]:
        if not days[0] <= event["date"] <= days[-1]:
            continue
        near_end = (days[-1] - event["date"]).days < span * (0.12 if wide else 0.3)
        ax.axvline(event["date"], color=INK, linewidth=1, linestyle=(0, (3, 2)))
        ax.annotate(textwrap.fill(event["label"], 26), (event["date"], 1.6), xytext=(-4 if near_end else 4, 0),
                    textcoords="offset points", ha="right" if near_end else "left", va="top", fontsize=7.5, color=INK)


def plot_ground_truth(results: list, path: Path) -> None:
    fig = plt.figure(figsize=(14, 15), facecolor="white")
    grid = fig.add_gridspec(4, 6, hspace=0.62, wspace=0.55, left=0.05, right=0.98, top=0.88, bottom=0.085,
                            height_ratios=[1.25, 1.25, 1, 1])
    slots = [grid[0, :], grid[1, :]] + [grid[r, c : c + 2] for r in (2, 3) for c in (0, 2, 4)]
    for i, result in enumerate(results):
        _site_panel(fig.add_subplot(slots[i]), result, wide=i < 2)
    fig.suptitle("Can free satellites see a furnace go down? Eight test sites, day by day", x=0.05, y=0.977, ha="left",
                 fontsize=16, fontweight="bold", color=INK)
    fig.text(0.05, 0.948, "Estimated activity from 0 (cold) to 1 (firing). Each reading moves the line by an amount that depends on how noisy "
             "the sensor is. With no reading, only the band widens.", fontsize=10, color=MUTED)
    fig.legend(
        handles=[
            Line2D([], [], color=BLUE, linewidth=2, label="Activity estimate"),
            Patch(color=BAND, label="90 percent range"),
            Line2D([], [], marker="o", linestyle="", color=ORANGE, markeredgecolor="white", markersize=7, label="Clear pass, hot pixels seen"),
            Line2D([], [], marker="o", linestyle="", markerfacecolor="white", markeredgecolor=MUTED, markersize=6.5, label="Clear pass, no hot pixels"),
            Line2D([], [], color=INK, linewidth=1, linestyle=(0, (3, 2)), label="Reported event"),
            Line2D([], [], marker="v", linestyle="", color=INK, markeredgecolor="white", markersize=9, label="Official layoff notice"),
        ],
        loc="upper left", bbox_to_anchor=(0.045, 0.943), ncol=6, frameon=False, fontsize=9, labelcolor=MUTED,
    )
    fig.text(0.05, 0.022, "\n".join(textwrap.wrap(SOURCES, 190)) + "\n" + CREDIT, fontsize=7.5, color=MUTED, va="bottom")
    fig.savefig(path, dpi=300)
    plt.close(fig)


def plot_observability(table: pd.DataFrame, title: str, path: Path) -> None:
    table = table.assign(hot=table.hot_ratio_of_clear.fillna(0.0))
    order = {t: i for i, t in enumerate(TIER_COLORS)}
    table = table.assign(rank=table.tier.map(order)).sort_values(["rank", "hot", "clear_sky_passes"], ascending=[True, False, False])
    fig, (left, right) = plt.subplots(1, 2, figsize=(13, 13.5), sharey=True, facecolor="white", gridspec_kw=dict(wspace=0.06))
    fig.subplots_adjust(left=0.24, right=0.97, top=0.89, bottom=0.075)
    y = range(len(table))
    colors = [TIER_COLORS[t] for t in table.tier]
    left.hlines(y, 0, table.hot, color=GRID, linewidth=1.5)
    left.scatter(table.hot, y, s=48, color=colors, edgecolor="white", linewidth=0.8, zorder=3)
    right.barh(y, table.clear_sky_passes, color=colors, height=0.55)
    left.set_xlim(-0.03, 1.05)
    left.set_yticks(list(y), [f"{n} ({c})" for n, c in zip(table.name, table.country)])
    left.set_ylim(len(table) - 0.3, -0.7)
    left.set_title("Share of clear passes showing heat", loc="left", fontsize=10, color=INK)
    right.set_title("Clear passes in 12 months", loc="left", fontsize=10, color=INK)
    for ax in (left, right):
        _style(ax)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
    left.tick_params(axis="y", labelsize=8.5, labelcolor=INK)
    counts = table.tier.value_counts()
    fig.suptitle(title, x=0.03, y=0.975, ha="left", fontsize=16, fontweight="bold", color=INK)
    fig.text(0.03, 0.944, f"Heat is visible somewhere in the plant complex at {counts.get('TIER_1_SWIR_CLEAR', 0)} of {len(table)} sites, "
             "December 2025 to November 2026. This does not show that any single furnace is running.", fontsize=9.5, color=MUTED)
    fig.legend(handles=[Line2D([], [], marker="o", linestyle="", color=c, markersize=8, label=f"{TIER_NAMES[t]}: {counts.get(t, 0)}")
                        for t, c in TIER_COLORS.items()],
               loc="upper left", bbox_to_anchor=(0.022, 0.938), ncol=3, frameon=False, fontsize=9.5, labelcolor=MUTED)
    fig.text(0.03, 0.02, "\n".join(textwrap.wrap(SOURCES, 180)) + "\n" + CREDIT, fontsize=7.5, color=MUTED, va="bottom")
    fig.savefig(path, dpi=300)
    plt.close(fig)
