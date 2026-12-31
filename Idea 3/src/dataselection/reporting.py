"""Writes the CSV, underwriting YAML, memo and the auto-generated blocks of DIAGNOSTICS.md."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from dataselection.adapters.zoning_memo_llm import render_memo

CSV_NAME, YAML_NAME, MEMO_NAME = "pge_top5_edge_ai_warehouses.csv", "pge_top5_underwriting.yaml", "ic_memo_top_site.md"


def memo_name(run: dict[str, Any], rank: int) -> str:
    """Rank 1 keeps the spec's file name; every other rank gets its own file so it cannot overwrite the top-site memo."""
    if rank == 1:
        return MEMO_NAME
    site = next(x["site"] for x in run["sites"] if x["rank"] == rank)
    city = re.sub(r"[^a-z0-9]+", "_", (site["place"] or site["structure_id"]).split(",")[0].lower())
    return f"ic_memo_rank{rank}_{city}.md"


def flatten(site: dict[str, Any]) -> dict[str, Any]:
    """One CSV row; ranges become _low / _mid / _high columns."""
    review = site["review"] or {"building_type": "not_reviewed", "note": ""}
    row: dict[str, Any] = {"rank": site["rank"], "aerial_building_type": review["building_type"], "aerial_note": review["note"]}
    z = site["zoning"]
    row |= {"zoning_district": z["district"], "zoning_data_center": z["status"], "zoning_permit": z["permit"], "zoning_verification": z["verification"], "zoning_note": z["note"]}
    for part in ("site", "thermal", "diesel", "underwriting"):
        for k, v in site[part].items():
            if k in row or (part == "underwriting" and k == "site_id"):
                if k == "warnings":
                    row[k] = "; ".join(filter(None, [row[k], *v]))
                continue
            if isinstance(v, dict):
                row.update({f"{k}_{q}": v[q] for q in ("low", "mid", "high")})
            else:
                row[k] = "; ".join(map(str, v)) if isinstance(v, list) else v
    row["warnings"] = "; ".join(filter(None, [row["warnings"], *z["warnings"]]))
    return row


def write_outputs(run: dict[str, Any], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [out_dir / CSV_NAME, out_dir / YAML_NAME, out_dir / MEMO_NAME]
    pd.DataFrame([flatten(s) for s in run["sites"]]).to_csv(paths[0], index=False)
    paths[1].write_text(yaml.safe_dump(run, sort_keys=False, allow_unicode=True, width=160), encoding="utf-8")
    paths[2].write_text(render_memo(run), encoding="utf-8")
    return paths


def replace_block(text: str, name: str, body: str) -> str:
    """Swap the content between ``<!-- AUTO:name -->`` and ``<!-- /AUTO:name -->``."""
    pattern = re.compile(rf"(<!-- AUTO:{name} -->\n).*?(<!-- /AUTO:{name} -->)", re.DOTALL)
    if not pattern.search(text):
        raise ValueError(f"DIAGNOSTICS.md is missing the AUTO:{name} block")
    return pattern.sub(lambda m: m.group(1) + body.rstrip("\n") + "\n" + m.group(2), text)


def schema_block(s: dict[str, Any]) -> str:
    return "\n".join([
        f"- **Endpoint**: `{s['url']}` (layer `{s['layer_name']}`, max record count {s['max_record_count']})",
        f"- **Verified load field**: `{s['load_field']}` ({s['load_field_type']})",
        f"- **Generation/PV fields present but never requested**: {', '.join(f'`{f}`' for f in s['excluded_generation_fields']) or 'none'}",
        f"- **All live fields**: {', '.join(f'`{f}`' for f in s['fields'])}",
    ])


def update_diagnostics(path: Path, run: dict[str, Any]) -> None:
    text = path.read_text(encoding="utf-8")
    funnel = ["| Funnel layer (in run order) | Count | Notes |", "| :--- | ---: | :--- |"]
    funnel += [f"| {f['layer']} | {f['count']:,} | {f['note']} |" for f in run["funnel"]]
    total = sum(run["height_tiers"].values())
    tiers = ["| Tier | Buildings | Share | Notes |", "| :--- | ---: | ---: | :--- |"]
    notes = {
        "PC_3DEP_HAG_COG": "Primary: Planetary Computer `3dep-lidar-dsm` minus `3dep-seamless`, HTTP range",
        "AWS_3DEP_EPT": "Secondary: `s3://usgs-lidar-public` octree nodes, decoded with `laspy`",
        "USA_STRUCTURES_HEIGHT_FALLBACK": "Tertiary: `HEIGHT` attribute, already in metres",
        "NO_HEIGHT_FROM_ANY_TIER": "Dropped; height could not be established",
    }
    tiers += [f"| `{k}` | {run['height_tiers'].get(k, 0)} | {run['height_tiers'].get(k, 0) / total:.3f} | {n} |" for k, n in notes.items()]
    stamp = f"Run generated {run['generated_at_utc']}, region: {run['region']}.\n\n"
    for name, body in (("funnel", stamp + "\n".join(funnel)), ("height", stamp + "\n".join(tiers)), (f"schema_{run['utility']}", schema_block(run["schema"]))):
        text = replace_block(text, name, body)
    path.write_text(text, encoding="utf-8")
