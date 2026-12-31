"""P1 zoning check: offline tests for the GIS lookup, the PDF reader's quote check and every fallback."""

import json
from types import SimpleNamespace as NS

import httpx
import pytest
from shapely.geometry import box, mapping

from dataselection import cli
from dataselection import pipeline as pl
from dataselection.adapters.zoning_gis import ZoningGisAdapter
from dataselection.adapters.zoning_memo_llm import recommendation, zoning_section
from dataselection.adapters.zoning_pdf_llm import ZoningFact, ZoningPdfReader, ZoningReading, page_texts, select_pages, verify_facts
from dataselection.config import load_yaml

pytest.importorskip("pypdf")
pytest.importorskip("anthropic")
CFG = load_yaml("zoning.yaml")
B = box(-121.95, 37.51, -121.949, 37.511)


def make_pdf(pages: list[list[str]]) -> bytes:
    """Smallest valid text PDF: one Helvetica text block per page."""
    objs, kids = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"], []
    for lines in pages:
        body = "BT /F1 10 Tf 40 740 Td 14 TL " + " ".join(f"({x}) Tj T*" for x in lines) + " ET"
        kids.append(len(objs) + 1)
        objs += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs) + 2} 0 R >>",
                 f"<< /Length {len(body)} >>\nstream\n{body}\nendstream"]
    objs[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>"
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    return (out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode("latin-1")


PDF = make_pdf([["Cover page"], ["Use table M1 BPRD", "Data Center   P   P   n/a"], ["Parks"], ["All uses in the BPRD Zone must take place within an enclosed building."]])


class FakeClaude:
    def __init__(self, reading=None, stop="end_turn", tokens=1000):
        self.reading, self.stop, self.tokens, self.calls = reading, stop, tokens, []
        self.messages = NS(count_tokens=lambda **kw: NS(input_tokens=self.tokens))
        self.beta = NS(messages=NS(parse=self.parse))

    def parse(self, **kw):
        self.calls.append(kw)
        return NS(stop_reason=self.stop, parsed_output=self.reading, usage=NS(input_tokens=1000, output_tokens=100), model=kw["model"])


def fact(topic, quote, page):
    return ZoningFact(topic=topic, finding="f", page=page, quote=quote)


def reading(*facts, status="permitted"):
    return ZoningReading(data_center_status=status, permit_type="P", facts=list(facts))


def test_reads_only_relevant_pages_and_keeps_only_quotes_found_in_the_pdf():
    claude = FakeClaude(reading(
        fact("data_center_use", "Data Center P P n/a", 1),
        fact("outdoor_equipment", "must take place within an\nenclosed building", 1),  # wrong page: corrected to 4
        fact("noise", "Generators may not exceed 55 decibels at night", 2),  # invented: dropped
        fact("other", "BPRD", 1),  # too short to prove anything
    ))
    r = ZoningPdfReader(CFG, claude).read(PDF, "Milpitas", "BPRD")
    assert r["pages_read"] == [2, 4] and r["status"] == "permitted" and r["method"] == "LLM:claude-opus-5-6"
    assert [(f["topic"], f["page"]) for f in r["facts"]] == [("data_center_use", 2), ("outdoor_equipment", 4)]
    assert len(r["dropped_facts"]) == 2 and any("QUOTES_DROPPED" in w for w in r["warnings"])
    assert r["usage"]["approx_usd"] == pytest.approx(0.006)


def test_status_without_a_verified_quote_stays_unknown():
    r = ZoningPdfReader(CFG, FakeClaude(reading(fact("data_center_use", "Data Center is always welcome here", 1)))).read(PDF, "Milpitas", "BPRD")
    assert r["status"] == "unknown" and any("STATUS_UNSUPPORTED" in w for w in r["warnings"])


@pytest.mark.parametrize("claude", [
    FakeClaude(None, stop="refusal"), FakeClaude(reading(), stop="schema_enforcement_failed"), FakeClaude(reading(), tokens=10**7),
    NS(messages=NS(count_tokens=lambda **kw: (_ for _ in ()).throw(TypeError("no credentials")))),
])
def test_every_llm_failure_falls_back_to_a_keyword_scan(claude):
    r = ZoningPdfReader(CFG, claude).read(PDF, "Milpitas", "BPRD")
    assert r["method"] == "KEYWORD_SCAN" and r["status"] == "unknown" and any("LLM_UNAVAILABLE" in w for w in r["warnings"])
    assert [f["page"] for f in r["facts"]] == [2, 4]


def test_pdf_without_text_or_matches():
    assert "SCAN" in ZoningPdfReader(CFG).read(make_pdf([[]]), "X", "Y")["warnings"][0]
    assert "NO_MATCH" in ZoningPdfReader(CFG).read(make_pdf([["Parks and trees"]]), "X", "IG")["warnings"][0]


def test_page_selection_matches_whole_district_codes_and_respects_the_cap():
    texts = ["IG zone", "IGX zone", "C-IG zone", "Data centers", "generator"]
    assert select_pages(texts, "IG", CFG) == [1, 4, 5]
    assert select_pages(texts, "IG", {**CFG, "llm": {"max_pages": 1}}) == [4]


def test_nothing_private_is_sent():
    claude = FakeClaude(reading())
    ZoningPdfReader(CFG, claude).read(PDF, "Milpitas", "BPRD")
    sent = json.dumps([claude.calls[0]["system"], claude.calls[0]["messages"]]).lower()
    assert not any(x in sent for x in ("shixuan", "shawn", "dataselection", "@", "usas-"))


def gis(features, cities=None):
    c = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"features": features})))
    return ZoningGisAdapter(c, cities or CFG["cities"])


def zone(code, geom, field="ZP_DIST"):
    return {"properties": {field: code}, "geometry": mapping(geom)}


async def test_district_lookup_takes_the_largest_share_and_flags_conflicts():
    west, south, east, north = B.bounds
    split = west + 0.8 * (east - west)
    z = await gis([zone("I-S", box(split, south, east + 1, north)), zone("C-R", box(west - 1, south, split, north))]).check("Fremont, Alameda County", B)
    assert z["district"] == "C-R" and z["share"] == pytest.approx(0.8) and z["status"] == "not_allowed"
    assert {w.split(":")[0] for w in z["warnings"]} == {"ZONING_SPLIT", "ZONING_CONFLICT", "ZONING_SECONDARY_SOURCE"}


async def test_unknown_city_district_or_broken_map_never_raises():
    assert (await gis([]).check("Hayward, Alameda County", B))["status"] == "unknown"
    assert (await gis([]).check("", B))["status"] == "unknown"
    assert "could not be read" in (await gis([]).check("Fremont", B))["warnings"][0]
    assert "no rule is recorded" in (await gis([zone("Q-9", B)]).check("Fremont", B))["warnings"][0]


def test_reading_that_disagrees_with_the_rule_is_flagged(tmp_path):
    base = {"city": "San Jose", "district": "IP", "status": "conditional", "warnings": []}
    assert pl.load_reading(base, tmp_path) is None
    pl.reading_path(tmp_path, "San Jose", "IP").write_text(json.dumps({"status": "not_allowed"}), encoding="utf-8")
    out = pl.attach_reading(base, pl.load_reading(base, tmp_path))
    assert out["warnings"][0].startswith("ZONING_DISAGREEMENT") and base["warnings"] == []
    assert pl.attach_reading(base, {"status": "conditional"})["warnings"] == []


def test_zoning_conflict_outranks_good_numbers_in_the_recommendation():
    uw = {"project_npv_usd": {"low": 1, "mid": 2}, "project_irr": {"mid": 0.2}}
    z = {"city": "Fremont", "district": "C-R", "status": "not_allowed", "note": "Retail district."}
    assert recommendation(uw, {"building_type": "warehouse", "note": ""}, z)[0].startswith("DO NOT ADVANCE: ZONING")
    assert recommendation(uw, {"building_type": "warehouse", "note": ""}, {**z, "status": "conditional"})[0] == "ADVANCE"


def test_memo_section_shows_quotes_and_how_they_were_read():
    z = {"city": "Milpitas", "district": "BPRD", **CFG["cities"]["Milpitas"]["rules"]["BPRD"], "reading": {
        "method": "LLM:m", "facts": [{"finding": "Allowed", "quote": "Data\nCenter P", "page": 76}]}}
    text = "\n".join(zoning_section(z))
    assert '| Allowed | "Data Center P" | 76 |' in text and "word for word" in text and "read in the city's own code" in text
    z["reading"]["method"] = "KEYWORD_SCAN"
    text = "\n".join(zoning_section(z))
    assert "only searched for keywords" in text and "Pages with matches: 76." in text and "| Allowed |" not in text


def test_cli_reads_a_local_pdf(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cli, "ZoningPdfReader", lambda cfg: ZoningPdfReader(cfg, FakeClaude(None, stop="refusal")))
    (tmp_path / "z.pdf").write_bytes(PDF)
    cli.main(["read-zoning", "--city", "San Jose", "--district", "BPRD", "--pdf", str(tmp_path / "z.pdf")])
    assert "KEYWORD_SCAN" in capsys.readouterr().out and (tmp_path / "zoning" / "san_jose_bprd.json").exists()
    with pytest.raises(SystemExit, match="Save the zoning PDF"):
        cli.main(["read-zoning", "--city", "San Jose", "--district", "IP"])


def test_rules_are_complete_and_carry_no_percent_or_numbers_for_the_engines():
    for city in CFG["cities"].values():
        for rule in city["rules"].values():
            assert rule["status"] in {"permitted", "conditional", "not_allowed"} and rule["verification"] in {"PRIMARY", "SECONDARY"}
            assert rule["source"] and rule["checked"]


def test_verify_handles_out_of_range_pages():
    kept, dropped = verify_facts([fact("other", "Data Center P P n/a", 99)], [2], page_texts(PDF))
    assert kept[0]["page"] == 2 and not dropped
