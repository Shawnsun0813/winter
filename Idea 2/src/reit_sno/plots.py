"""The cash rent waterfall and the per-box timing view, as one 300-DPI PNG."""

from __future__ import annotations

import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.lines import Line2D

DPI = 300
INK, INK_2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
MODEL, TARGET, RANGE = "#257de0", "#f47230", "#b6d5f8"


def quarter_index(label: str) -> int:
    return int(label[:4]) * 4 + int(label[-1]) - 1


def quarter_text(index: int) -> str:
    return f"{index // 4} Q{index % 4 + 1}"


def waterfall_steps(table: pd.DataFrame, column: str) -> pd.DataFrame:
    """Annual rent starting in each quarter, and the running total before it."""
    added = table.groupby(table[column].map(quarter_index))["annual_cash_base_rent_usd"].sum().sort_index()
    return pd.DataFrame({"added": added, "before": added.cumsum() - added})


def short_label(property_id: str, project: str, limit: int = 30) -> str:
    """Center and tenant names, cut at a word."""
    center = property_id.split("-", 1)[1].replace("-", " ").title().replace(" At ", " at ")
    center = re.sub(r"^The | Center( West)?$", "", center)
    tenant = re.search(r"\b(?:with|for)\s+(.+)$", project)
    name = re.sub(r"^(?:two new pads for|free standing)\s+|\s*\(open\)$", "", tenant[1] if tenant else project)
    if len(name) > limit:
        name = name[:limit].rsplit(" ", 1)[0].removesuffix(" and") + "…"
    return f"{center}: {name}"


def money(usd: float) -> str:
    return f"${usd / 1e6:.1f}M" if usd >= 50_000 else "<$0.1M"


def render(table_path: Path, png_path: Path, credit: str) -> Path:
    table = pd.read_csv(table_path)
    model, target = (waterfall_steps(table, c) for c in ("expected_cash_rent_quarter", "management_target_quarter"))
    total = table.annual_cash_base_rent_usd.sum() / 1e6
    first = min(model.index.min(), target.index.min(), table.expected_cash_rent_quarter_low.map(quarter_index).min())
    last = max(model.index.max(), target.index.max(), table.expected_cash_rent_quarter_high.map(quarter_index).max())
    quarters = list(range(first, last + 1))

    plt.rcParams.update({"font.family": ["Segoe UI", "DejaVu Sans"], "font.size": 10, "text.color": INK,
                         "axes.edgecolor": AXIS, "xtick.color": INK_2, "ytick.color": INK_2})
    fig, (top, low) = plt.subplots(2, 1, figsize=(12, 12.4), height_ratios=[1, 1.25], facecolor=SURFACE, sharex=True)
    fig.subplots_adjust(left=0.385, right=0.97, top=0.885, bottom=0.095, hspace=0.27)

    top.bar(model.index, model.added / 1e6, bottom=model.before / 1e6, width=0.52, color=MODEL, zorder=3)
    for q, row in model.iterrows():
        fits = row.added / 1e6 > total * 0.08  # inside the bar when there is room, so it never meets the target line
        top.annotate(f"+{row.added / 1e6:.1f}", (q, (row.before + row.added) / 1e6), xytext=(0, -5 if fits else 4),
                     textcoords="offset points", ha="center", va="top" if fits else "bottom",
                     color=SURFACE if fits else INK, zorder=6)
    running = target.added.reindex(quarters, fill_value=0).cumsum() / 1e6
    top.step([first - 0.5, *quarters, last + 0.5], [running.iloc[0], *running, running.iloc[-1]], where="mid",
             color=TARGET, linewidth=2, zorder=4)
    top.set_ylim(0, total * 1.14)
    top.set_ylabel("Annual cash rent started, USD millions", color=INK_2)
    top.set_title("Rent coming online, quarter by quarter", loc="left", fontsize=12, fontweight="bold", pad=26)
    top.legend(handles=[Line2D([], [], color=MODEL, linewidth=7, label="Model, mid case (each bar adds to the last)"),
                        Line2D([], [], color=TARGET, linewidth=2, label="Management target, running total")],
               loc="lower left", bbox_to_anchor=(0, 1.0), ncols=2, frameon=False, borderaxespad=0, handlelength=1.6)

    def started(column: str, by: int) -> float:
        return table.annual_cash_base_rent_usd[table[column].map(quarter_index) <= by].sum()

    # The quarter where target and model differ most, written beside the chart.
    worst = max(quarters, key=lambda q: abs(started("management_target_quarter", q) - started("expected_cash_rent_quarter", q)))
    fig.text(0.02, 0.805, f"Rent started by {quarter_text(worst)}", fontsize=11, color=INK_2)
    for k, (name, column) in enumerate((("Management target", "management_target_quarter"), ("Model, mid case", "expected_cash_rent_quarter"),
                                        ("Model, fastest case", "expected_cash_rent_quarter_low"))):
        fig.text(0.02, 0.765 - k * 0.062, money(started(column, worst)), fontsize=22, fontweight="bold")
        fig.text(0.02, 0.748 - k * 0.062, name, fontsize=10, color=INK_2)

    boxes = table.assign(rank=table.annual_cash_base_rent_usd).sort_values("rank").reset_index(drop=True)
    for y, row in boxes.iterrows():
        lo, mid, hi = (quarter_index(row[f"expected_cash_rent_quarter{s}"]) for s in ("_low", "", "_high"))
        low.plot([lo, hi], [y, y], color=RANGE, linewidth=7, solid_capstyle="round", zorder=2)
        goal = quarter_index(row.management_target_quarter)
        low.plot(goal, y + (0.3 if goal == mid else 0), marker="D", markersize=7.5, color=TARGET,
                 markeredgecolor=SURFACE, markeredgewidth=1.5, zorder=4)
        low.plot(mid, y, marker="o", markersize=9, color=MODEL, markeredgecolor=SURFACE, markeredgewidth=1.5, zorder=3)
    low.set_yticks(range(len(boxes)), [
        f"{short_label(r.property_id, r.anchor_box_label)}{' *' if pd.notna(r.permit_id) else ''}   {money(r.annual_cash_base_rent_usd)}"
        for _, r in boxes.iterrows()
    ], color=INK)
    low.set_ylim(-0.7, len(boxes) - 0.3)
    low.set_title("Each box: target against model range", loc="left", fontsize=12, fontweight="bold", pad=26)
    low.legend(handles=[Line2D([], [], color=RANGE, linewidth=7, label="Model, low to high"),
                        Line2D([], [], color=MODEL, marker="o", linestyle="", markersize=9, label="Model, mid"),
                        Line2D([], [], color=TARGET, marker="D", linestyle="", markersize=7.5, label="Management target")],
               loc="lower left", bbox_to_anchor=(0, 1.0), ncols=3, frameon=False, borderaxespad=0, handlelength=1.6)
    low.set_xticks(quarters, [quarter_text(q) for q in quarters])
    low.set_xlim(first - 0.6, last + 0.6)
    top.tick_params(axis="x", labelbottom=True)
    for ax, axis in ((top, "y"), (low, "x")):
        ax.grid(axis=axis, color=GRID, linewidth=0.8, zorder=0)
        ax.set_axisbelow(True)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(length=0)

    permits = int(table.permit_id.notna().sum())
    fig.text(0.02, 0.965, f"Urban Edge: when ${total:.1f}M of project rent could start paying", fontsize=17, fontweight="bold")
    fig.text(0.02, 0.937, f"{len(table)} projects in its signed-not-open pipeline. Modelled from assumed build times, not a forecast by the company.",
             fontsize=11, color=INK_2)
    fig.text(0.02, 0.022, (
        f"* Stage read from a city permit ({permits} of {len(table)}). The other stages are inferred from project spend. "
        "Rent is implied: project cost × 12% average yield disclosed by the company.\n"
        f"Management target is the disclosed stabilization quarter. Source: SEC filings and city permits, as of {table.as_of_utc[0][:10]}. {credit}"
    ), fontsize=8.5, color=INK_2, linespacing=1.5)
    fig.savefig(png_path, dpi=DPI, facecolor=SURFACE)
    plt.close(fig)
    return png_path
