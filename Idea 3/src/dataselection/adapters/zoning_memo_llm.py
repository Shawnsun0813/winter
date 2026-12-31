"""IC memo renderer. P0 uses this deterministic Markdown template for every number and every sentence.

LLM prose polish and zoning-PDF parsing are P1 (Task 4); with no key configured the template IS the memo.
"""

from __future__ import annotations

from typing import Any

LOOKS = {"warehouse": "yes", "not_warehouse_likely": "probably not", "unclear": "unclear", None: "not reviewed"}
CREDIT = "Drafted by Claude (Anthropic), based on the direction of Shixuan Sun."


def usd(v: float) -> str:
    sign, v = "-" if v < 0 else "", abs(v)
    return f"{sign}USD {v / 1e6:,.1f}M" if v >= 1e6 else f"{sign}USD {v:,.0f}"


def _row(label: str, r: dict[str, float], fmt: Any) -> str:
    return f"| {label} | {fmt(r['low'])} | {fmt(r['mid'])} | {fmt(r['high'])} |"


def _opt(v: float | None, unit: str) -> str:
    return "not published" if v is None else f"{v:.2f} {unit}"


ZONING = {"permitted": "allowed", "conditional": "needs a use permit", "not_allowed": "**not allowed**", "unknown": "unknown"}


def recommendation(uw: dict[str, Any], review: dict[str, Any] | None = None, zoning: dict[str, Any] | None = None) -> tuple[str, str]:
    npv, irr = uw["project_npv_usd"], uw["project_irr"]
    if zoning and zoning["status"] == "not_allowed":
        return (
            "DO NOT ADVANCE: ZONING CONFLICT",
            f"The site is in {zoning['city']} district {zoning['district']}, where data centers are not allowed. {zoning['note']} "
            f"The base case NPV of {usd(npv['mid'])} assumes the project can be permitted, so it does not apply unless the city confirms otherwise in writing.",
        )
    if review and review["building_type"] != "warehouse":
        return (
            "HOLD UNTIL THE BUILDING TYPE IS CONFIRMED",
            f"The numbers pass (base case NPV {usd(npv['mid'])}, IRR {irr['mid']:.3f}), but aerial photos suggest this may not be a warehouse. "
            f"{review['note']} Confirm the building type first, or move to the next-ranked site.",
        )
    if npv["mid"] <= 0:
        return "DO NOT ADVANCE", f"The base case loses money: NPV {usd(npv['mid'])}, IRR {irr['mid']:.3f}."
    if npv["low"] > 0:
        return "ADVANCE", f"NPV is positive even in the downside case ({usd(npv['low'])})."
    return (
        "ADVANCE TO DILIGENCE, NOT TO COMMITMENT",
        f"The base case works (NPV {usd(npv['mid'])}, IRR {irr['mid']:.3f}), but the downside case loses {usd(-npv['low'])}. "
        "Spend on the utility study and site survey before any purchase deposit.",
    )


def passed_over(run: dict[str, Any], rank: int) -> list[str]:
    """Why this memo is not about a higher-ranked site. Empty for rank 1."""
    lines = []
    for x in sorted((x for x in run["sites"] if x["rank"] < rank), key=lambda x: x["rank"]):
        reasons = [f"data centers are not allowed in its zoning district ({x['zoning']['district']})"] if x["zoning"]["status"] == "not_allowed" else []
        if (x["review"] or {}).get("building_type") != "warehouse":
            reasons.append("aerial photos do not confirm it is a warehouse")
        reasons += [w.split(": ", 1)[1].rstrip(".") for w in x["site"]["warnings"] if w.startswith("BANK_CAPACITY_UNVERIFIED")]
        npv = usd(x["underwriting"]["project_npv_usd"]["mid"])
        lines.append(f"- **Rank {x['rank']}, {x['site']['place']}** (mid NPV {npv}): {'; '.join(reasons) or 'no open flag; it ranks higher on NPV alone'}.")
    return ["## Why not the higher-ranked sites", "", *lines, ""] if lines else []


def zoning_section(z: dict[str, Any]) -> list[str]:
    trust = {"PRIMARY": "read in the city's own code", "SECONDARY": "from a secondary source, not yet confirmed in the city's code"}.get(z["verification"], "no rule on file")
    lines = [
        "## Zoning", "",
        "| Question | Answer |", "| :--- | :--- |",
        f"| District (city zoning map) | {z['city']} {z['district'] or 'not found'} |",
        f"| Data center use | {ZONING[z['status']]} |",
        f"| Permit | {z['permit'] or 'not known'} |",
        f"| How sure | {trust}{', checked ' + z['checked'] if z['checked'] else ''} |",
        "", *([z["note"], ""] if z["note"] else []), *([f"Source: {z['source']}.", ""] if z["source"] else []),
    ]
    r = z["reading"]
    if r and r["facts"]:
        if not r["method"].startswith("LLM"):
            pages = ", ".join(map(str, sorted({f["page"] for f in r["facts"]})))
            return [*lines, f"The zoning code PDF was only searched for keywords, not read by an AI model. Pages with matches: {pages}. Some may cover other uses or districts.", ""]
        lines += ["**From the zoning code PDF** (read by an AI model; a program then found each quote word for word in the PDF)", "", "| Finding | Quote | PDF page |", "| :--- | :--- | ---: |"]
        lines += [f"| {f['finding']} | \"{' '.join(f['quote'].split())}\" | {f['page']} |".replace("\n", " ") for f in r["facts"]]
        lines.append("")
    return lines


def render_memo(run: dict[str, Any], rank: int = 1) -> str:
    s = next(x for x in run["sites"] if x["rank"] == rank)
    c, t, d, uw, f, bess = s["site"], s["thermal"], s["diesel"], s["underwriting"], run["finance_assumptions"], run["bess"]
    call, why = recommendation(uw, s["review"], s["zoning"])
    review = s["review"] or {"note": "Not yet reviewed.", "date": "n/a"}
    place = c["place"] or f"{c['lat']:.4f}, {c['lon']:.4f}"
    irr3, num1 = (lambda v: f"{v:.3f}"), (lambda v: f"{v:.1f}")
    pm, no2, ixp = s["air_monitors"]["pm25"], s["air_monitors"]["no2"], s["nearest_ixp"]
    density = uw["power_mw"] * 1e6 / c["footprint_sqft"]
    months = uw["months_to_energization"]
    limits = {"line section": c["section_load_mw"], "feeder": c["feeder_load_mw"], "substation bank": c["bank_load_mw"]}
    binding = min((k for k, v in limits.items() if v is not None), key=lambda k: limits[k])
    air = (
        f"**Triggered**: {'; '.join(d['trigger_reasons'])}. The model adds {d['added_delay_months']['low']:.0f}-{d['added_delay_months']['high']:.0f} months "
        f"and {usd(d['tier4_dpf_scr_capex_usd']['low'])}-{usd(d['tier4_dpf_scr_capex_usd']['high'])} of Tier-4 Final DPF/SCR controls."
        if d["triggered_305m_buffer"]
        else "**Not triggered**: no K-12 school or hospital within 305 m of the building edge, so no delay or Tier-4 cost is added. "
        "Day-care centres and homes are not in this screen and can still matter to the air district."
    )
    monitor = "; ".join(
        f"{label} {m['value']:.1f} {unit} ({m['name']}, {m['year']}, {m['distance_m'] / 1000:.1f} km away{'' if m['complete'] else ', incomplete year'})"
        for label, m, unit in (("PM2.5", pm, "ug/m3"), ("NO2", no2, "ppb")) if m
    ) or "no monitor in range"
    notes = [*c["warnings"], *s["zoning"]["warnings"], *uw["warnings"]]
    peers = [
        f"| {x['rank']} | {x['site']['structure_id']} | {x['site']['place']} | {x['underwriting']['power_mw']:.1f} | {x['site']['footprint_sqft']:,.0f} | "
        f"{x['site']['ndsm_p95_m']:.1f} / {x['site']['ndsm_p50_m']:.1f} | {'yes' if x['diesel']['triggered_305m_buffer'] else 'no'} | {LOOKS[(x['review'] or {}).get('building_type')]} | {ZONING[x['zoning']['status']]} | "
        f"{x['underwriting']['project_irr']['mid']:.3f} | {usd(x['underwriting']['project_npv_usd']['mid'])} |"
        for x in run["sites"]
    ]
    return "\n".join([
        f"# Investment Committee Memo: {uw['power_mw']:.1f} MW Edge AI conversion, {place}",
        "",
        f"**Site** {c['structure_id']} at {c['lat']:.5f}, {c['lon']:.5f} | **Data as of** {uw['as_of_utc']} | **Generated** {uw['generated_at_utc']}",
        "",
        "> Pre-application screening memo. It does not replace a utility System Impact Study, an appraisal, or legal, tax and engineering advice.",
        "",
        f"## Recommendation: {call}",
        "",
        why,
        "",
        "| Return (pre-tax, unlevered) | Low | Mid | High |",
        "| :--- | ---: | ---: | ---: |",
        _row("Project IRR (decimal)", uw["project_irr"], irr3),
        _row("Project NPV", uw["project_npv_usd"], usd),
        _row("Total CapEx, including purchase", uw["total_capex_usd"], usd),
        _row("NPV gained vs. waiting 36 months for a substation", uw["speed_to_market_npv_delta_usd"], usd),
        _row("Billable IT power (MW)", uw["billable_it_mw"], lambda v: f"{v:.2f}"),
        _row("Months to energization", months, lambda v: f"{v:.0f}"),
        "",
        "Low, mid and high returns come from three full scenarios. Low stacks every unfavourable input at once; high stacks every favourable one. "
        "CapEx and months are listed in numeric order, so the lowest CapEx belongs to the highest-return scenario.",
        "",
        *passed_over(run, rank),
        "## Why this building",
        "",
        "| Test | Result | Threshold |",
        "| :--- | :--- | :--- |",
        f"| Load capacity | {c['load_hc_mw']:.2f} MW on feeder {c['feeder_name']}, {c['feeder_distance_m']:.0f} m away | >= 3.0 MW, <= 300 m |",
        f"| Fiber | {c['ixp_distance_km']:.1f} km to {c['nearest_ixp_name']} ({ixp['ix_count']} exchanges, {ixp['net_count']} networks) | <= 35 km |",
        f"| Footprint | {c['footprint_sqft']:,.0f} sq ft, {c['occupancy']} | 40,000-120,000 sq ft |",
        f"| Roof height (exterior) | {c['ndsm_p95_m']:.1f} m at the 95th percentile, {c['ndsm_p50_m']:.1f} m median | >= 9.5 m (95th percentile) |",
        f"| Roof flatness | {c['roof_flatness_std_m']:.2f} m standard deviation from a flat plane | Information only |",
        f"| Flood | FEMA zone {c['fema_flood_zone']} | Not A / AE / V / VE |",
        f"| Seismic | PGA {c['seismic_pga_g']:.2f} g, adds {usd(d['seismic_capex_usd']['low'])}-{usd(d['seismic_capex_usd']['high'])} | Adder applies at >= 0.40 g |",
        "",
        f"Height source: {c['height_source_tier']} ({c['height_source_detail']}, +/- {c['height_uncertainty_m']:.1f} m). "
        "Interior clear height is lower than exterior roof height, typically by 1 m or more, and must be measured on site.",
        "",
        f"Aerial check ({review['date']}): {review['note']} Source: {run['review_source']}.",
        "",
        *zoning_section(s["zoning"]),
        "## Power",
        "",
        f"The {c['load_hc_mw']:.2f} MW figure is the tightest of three published load limits; the **{binding}** binds.",
        "",
        "| Line section | Feeder | Substation bank |",
        "| ---: | ---: | ---: |",
        f"| {_opt(c['section_load_mw'], 'MW')} | {_opt(c['feeder_load_mw'], 'MW')} | {_opt(c['bank_load_mw'], 'MW')} |",
        "",
        f"- Utility analysis date: {c['lica_analysis_date'] or 'not published'}. Limiting factor on the line: {c['limiting_criteria'] or 'not published'}.",
        "- Hosting capacity is a snapshot, not a reservation. Another customer can take it before an application is filed.",
        f"- Putting all of it in this building means {density:.0f} W per sq ft of footprint. Liquid cooling, equipment yard space and floor loading all need checking.",
        "",
        "## Cooling and billable power",
        "",
        f"Weather: {t['hours_used']:,} valid hours at {t['station_id']} ({s['weather_source']}). "
        f"Heat-island allowance: {t['uhi_delta_c']['low']}-{t['uhi_delta_c']['high']} C (planning prior, not measured at this site).",
        "",
        "| | Low | Mid | High |",
        "| :--- | ---: | ---: | ---: |",
        _row("Annual average PUE", t["annual_avg_pue"], irr3),
        _row("Peak PUE (99.6th percentile hour)", t["peak_pue"], irr3),
        _row("IT power, annual average (MW)", t["billable_it_mw_avg"], lambda v: f"{v:.2f}"),
        _row("IT power, hottest hours (MW)", t["billable_it_mw_peak"], lambda v: f"{v:.2f}"),
        "",
        "The low case leases only the hottest-hour power. Mid and high assume the battery carries the extra cooling load in those hours.",
        "",
        f"## Backup diesel air permit ({d['rule_jurisdiction']})",
        "",
        air,
        "",
        f"Background air: {monitor}.",
        "",
        "## Tariff and battery",
        "",
        f"- Tariff: {uw['tariff_id']}, rates effective {run['tariff_effective']}. Year-1 bill: {usd(uw['annual_utility_bill_usd']['low'])}-{usd(uw['annual_utility_bill_usd']['high'])}.",
        f"- The model assumes tenants reimburse {f['power_cost_recovery_share']['low']:.2f}-{f['power_cost_recovery_share']['high']:.2f} of that bill.",
        f"- Battery: {uw['power_mw'] * bess['bess_mw_per_site_mw']:.1f} MW / {uw['power_mw'] * bess['bess_mw_per_site_mw'] * bess['duration_hours']:.1f} MWh. "
        f"Year-1 savings: {usd(uw['bess_annual_savings_usd']['low'])}-{usd(uw['bess_annual_savings_usd']['high'])}.",
        f"- Sec. 48E credit at {bess['itc_rate_base']:.2f}: {usd(uw['bess_itc_usd']['low'])}-{usd(uw['bess_itc_usd']['high'])}. "
        "It applies to the battery only, a small part of total CapEx. Energy-community status is not claimed.",
        "",
        "## What moves the answer (base case)",
        "",
        "| Change | IRR | NPV |",
        "| :--- | ---: | ---: |",
        *[f"| {x['scenario']} | {x['irr']:.3f} | {usd(x['npv_usd'])} |" for x in s["sensitivities"]],
        "",
        "## Open items before a letter of intent",
        "",
        "1. File a load application with the utility and get written capacity. This is the largest single risk.",
        "2. Survey clear height, slab, roof structure and column grid.",
        "3. Confirm ownership, tenancy and asking price. None of these are in this screen. Get a written zoning confirmation from the city.",
        "4. Get fiber route quotes; distance to an exchange is not a lit path.",
        "5. Meet the air district on generator count, run hours and nearby homes.",
        "",
        "**Flags raised by the engine**",
        "",
        *[f"- {n}" for n in notes],
        "",
        "## Top 5 comparison",
        "",
        "| Rank | Building | Place | MW | Sq ft | Height p95 / median (m) | Air-permit flag | Looks like a warehouse | Data center zoning | Mid IRR | Mid NPV |",
        "| ---: | :--- | :--- | ---: | ---: | ---: | :---: | :---: | :---: | ---: | ---: |",
        *peers,
        "",
        "Ranked by base-case NPV, with at most one site per feeder and per substation bank so no two sites claim the same megawatts.",
        "",
        "## Key assumptions",
        "",
        "| Input | Low | Mid | High |",
        "| :--- | ---: | ---: | ---: |",
        _row("Rent (USD per billable IT kW-month, power separate)", f["rent_usd_per_kw_month"], num1),
        _row("Occupancy (decimal)", f["occupancy"], lambda v: f"{v:.2f}"),
        _row("Conversion CapEx per IT MW", f["conversion_capex_usd_per_mw_it"], usd),
        _row("Purchase price (USD per sq ft)", f["acquisition_usd_per_sqft"], num1),
        _row("Exit cap rate (decimal)", f["exit_cap_rate"], irr3),
        _row("Discount rate (decimal)", f["discount_rate"], irr3),
        "",
        *[f"- {v}." for v in run["assumption_sources"].values()],
        "",
        "## Sources",
        "",
        *[f"- {x}" for x in uw["source_attribution"]],
        "",
        "---",
        "",
        f"*{CREDIT}*",
        "",
    ])
