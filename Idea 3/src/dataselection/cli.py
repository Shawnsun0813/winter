"""Command line: inspect-ica | run-vertical-slice | render-memo | read-zoning."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path

import yaml

from dataselection.adapters.http import SourceError, new_client, request
from dataselection.adapters.zoning_memo_llm import render_memo, usd
from dataselection.adapters.zoning_pdf_llm import ZoningPdfReader
from dataselection.config import ROOT, load_yaml
from dataselection.models import utc_now_iso
from dataselection.pipeline import CACHE_DIR, inspect_ica, reading_path, run_vertical_slice
from dataselection.reporting import YAML_NAME, memo_name, replace_block, schema_block, update_diagnostics, write_outputs

OUTPUT, DIAGNOSTICS = ROOT / "output", ROOT / "DIAGNOSTICS.md"


def read_zoning(city: str, district: str, pdf: Path | None) -> Path:
    """P1: read one city's zoning PDF for one district and save the result for the next slice run."""
    cfg = load_yaml("zoning.yaml")
    document = cfg["cities"].get(city, {}).get("document") or {}
    pdf = pdf or CACHE_DIR / "zoning" / f"{city.lower().replace(' ', '_')}_code.pdf"
    if not pdf.exists():
        if not document:
            raise SystemExit(f"No download address is configured for {city}. Save the zoning PDF from the city's website and pass it with --pdf.")

        async def download() -> bytes:
            async with new_client() as client:
                return (await request(client, "GET", document["url"])).content

        try:
            blob = asyncio.run(download())
        except SourceError as e:
            raise SystemExit(f"{city} did not allow the download ({e}). Save the PDF by hand and pass it with --pdf.") from e
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(blob)
    result = ZoningPdfReader(cfg).read(pdf.read_bytes(), city, district) | {"document": {**document, "file": pdf.name}, "read_at_utc": utc_now_iso()}
    path = reading_path(CACHE_DIR / "zoning", city, district)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(prog="dataselection", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    utilities = sorted(load_yaml("utility_endpoints.yaml")["utilities"])
    for name in ("inspect-ica", "run-vertical-slice"):
        sub.add_parser(name).add_argument("--utility", choices=utilities, default="pge_grip")
    sub.add_parser("render-memo").add_argument("--rank", type=int, default=1)
    zoning = sub.add_parser("read-zoning", help="P1, costs a little: Claude reads a zoning PDF (keyword scan if no API key)")
    zoning.add_argument("--city", required=True)
    zoning.add_argument("--district", required=True)
    zoning.add_argument("--pdf", type=Path)
    args = parser.parse_args(argv)

    if args.command == "inspect-ica":
        block = schema_block(asyncio.run(inspect_ica(args.utility)))
        DIAGNOSTICS.write_text(replace_block(DIAGNOSTICS.read_text(encoding="utf-8"), f"schema_{args.utility}", block), encoding="utf-8")
        print(block)
    elif args.command == "run-vertical-slice":
        run = asyncio.run(run_vertical_slice(args.utility))
        for path in write_outputs(run, OUTPUT):
            print("wrote", path)
        update_diagnostics(DIAGNOSTICS, run)
        for s in run["sites"]:
            u = s["underwriting"]
            print(s["rank"], s["site"]["structure_id"], s["site"]["place"], f"zoning {s['zoning']['district']}: {s['zoning']['status']}", f"{u['power_mw']:.2f} MW", f"IRR {u['project_irr']['mid']:.3f}", f"NPV {usd(u['project_npv_usd']['mid'])}")
    elif args.command == "read-zoning":
        path = read_zoning(args.city, args.district, args.pdf)
        r = json.loads(path.read_text(encoding="utf-8"))
        print(r["method"], "| status:", r["status"], "| permit:", r["permit"], "| usage:", r["usage"], "| pages:", r["pages_read"])
        for f in r["facts"]:
            print(f"  p{f['page']} [{f['topic']}] {f['finding']} <<{f['quote']}>>")
        for f in r["dropped_facts"]:
            print(f"  DROPPED [{f['topic']}] {f['finding']} <<{f['quote']}>>")
        print(*r["warnings"], f"wrote {path}", sep="\n")
    else:
        run = yaml.safe_load((OUTPUT / YAML_NAME).read_text(encoding="utf-8"))
        path = OUTPUT / memo_name(run, args.rank)
        path.write_text(render_memo(run, args.rank), encoding="utf-8")
        print("wrote", path)


if __name__ == "__main__":
    main()
