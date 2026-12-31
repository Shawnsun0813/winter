"""Offline adapter tests. No test here touches the network."""

from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import pytest

from reit_sno.adapters import permit_tracker as pt
from reit_sno.adapters import sec_item2_parser as sec
from reit_sno.adapters.http import PoliteClient
from reit_sno.adapters.sno_extractor import parse_ue_supplemental
from reit_sno.models import PropertyRecord

ROOT = Path(__file__).parents[1]
REGISTRY = pt.load_portals(ROOT / "config" / "municipal_portals.yaml")
TODAY = date(2026, 12, 31)
NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)


def polite(handler, **kwargs):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return PoliteClient(client, backoff_s=0, **kwargs)


def prop(portal, lat=30.2, lon=-97.88, parcel=None, name="Center", prefixes=()):
    return PropertyRecord(
        ticker="WSR", property_id="WSR-x", property_name=name, street_address="1 Main St", city="X", state="TX",
        postal_code=None, gla_sqft=1, lat=lat, lon=lon, county=None, apn_or_bbl=parcel,
        permit_api_status="NO_PUBLIC_REST_PORTAL" if portal is None else REGISTRY.portals[portal].platform,
        permit_portal=portal, permit_address_prefixes=list(prefixes), geocode_method="CENSUS_BATCH", address_source="t", item2_location="Austin",
        source_attribution="t", as_of_utc=NOW, generated_at_utc=NOW,
    )


def table(rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


async def test_http_retries_when_throttled_then_gives_up():
    calls = []

    def flaky(request):
        calls.append(1)
        return httpx.Response(429 if len(calls) < 3 else 200, json=[])

    assert (await polite(flaky).get("https://x.test/a")).status_code == 200
    with pytest.raises(RuntimeError, match="429"):
        await polite(lambda r: httpx.Response(429), attempts=2).get("https://x.test/a")


async def test_latest_10k_skips_the_amendment_and_caches(tmp_path):
    seen = []
    recent = {
        "form": ["10-K/A", "10-K", "10-K"], "accessionNumber": ["0-0-3", "0-0-2", "0-0-1"],
        "filingDate": ["2026-04-30", "2026-03-06", "2025-03-17"], "reportDate": ["2025-12-31"] * 3,
        "primaryDocument": ["a.htm", "b.htm", "c.htm"], "items": ["", "", ""],
    }

    def handler(request):
        seen.append(request)
        if "submissions" in str(request.url):
            return httpx.Response(200, json={"filings": {"recent": recent}})
        return httpx.Response(200, content="10,000± sf".encode("cp1252"))

    adapter = sec.SecEdgarAdapter(polite(handler), "ua-test", tmp_path)
    filing = await adapter.latest("0001175535", "10-K")
    assert filing.accession == "0-0-2"
    assert await adapter.document(filing) == "10,000± sf"
    before = len(seen)
    await adapter.document(filing)
    assert len(seen) == before
    assert all(r.headers["User-Agent"] == "ua-test" for r in seen)
    with pytest.raises(LookupError):
        await adapter.latest("0001175535", "20-F")


def test_wsr_item2_keeps_land_parcels_and_houston():
    html = "<p>we wholly-owned 3 commercial properties</p>" + table([
        ["Whitestone Properties:"], ["Lion Square", "Houston", "1980", "117,592", "96", "%"],
        ["Market Street", "Phoenix", "2003", "244,888", "95", "%"], ["Total/Weighted Average", "362,480"],
        ["Land Held for Development:"], ["Market Street", "Phoenix", "N/A", "-", "-", "%"], ["Grand Total", "1"],
    ])
    got = sec.parse_wsr_item2(html)
    assert [(p.name, p.location, p.gla_sqft) for p in got] == [
        ("Lion Square", "Houston", 117592), ("Market Street", "Phoenix", 244888),
        ("Market Street (land)", "Phoenix", None),
    ]
    assert sec.stated_property_count("WSR", html) == len(got)


def test_ue_item2_strips_lease_notes_and_carries_state():
    html = "<p>portfolio was comprised of 1 shopping centers, one outlet centers and zero malls</p>" + table([
        ["RETAIL PORTFOLIO:"], ["Maryland:"],
        ["Wheaton (leased through 2060)(3)", "66,000", "100.0%", "$18.35", "Best Buy"],
        ["Walnut Creek (Mt. Diablo)(4)", "7,000", "100.0%", "$70.56", "Sweetgreen"],
        ["Total Retail Portfolio", "73,000", "1%", "2"], ["Total Urban Edge Properties", "73,000"],
    ])
    got = sec.parse_ue_item2(html)
    assert [(p.name, p.location) for p in got] == [("Wheaton", "Maryland"), ("Walnut Creek (Mt. Diablo)", "Maryland")]
    assert sec.stated_property_count("UE", html) == 2


async def test_census_batch_then_single_retry_then_unmatched(caplog):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, text='"a","1 Main St","Match","Exact","1 MAIN ST","-97.5,30.1","1","L"\n"b","x","No_Match"\n')
        found = "2 Oak" in str(request.url.params["address"])
        match = [{"matchedAddress": "2 OAK ST, X, TX", "coordinates": {"x": -98.0, "y": 31.0}}] if found else []
        return httpx.Response(200, json={"result": {"addressMatches": match}})

    got = await sec.CensusGeocoderAdapter(polite(handler)).geocode({
        "a": ("1 Main St", "Austin", "TX", ""), "b": ("2 Oak", "Austin", "TX", ""), "c": ("3 Elm", "Austin", "TX", ""),
    })
    assert got == {"a": (-97.5, 30.1, "CENSUS_BATCH"), "b": (-98.0, 31.0, "CENSUS_SINGLE")}
    assert "no match for c" in caplog.text
    assert await sec.CensusGeocoderAdapter(polite(handler)).geocode({}) == {}


async def test_single_geocoder_rejects_a_sound_alike_street(caplog):
    offer = {"matchedAddress": "4801 OVERTON HOLLOW, FORT WORTH, TX, 76109", "coordinates": {"x": -97.4, "y": 32.7}}
    reply = {"result": {"addressMatches": [offer]}}
    http = polite(lambda r: httpx.Response(200, text="") if r.method == "POST" else httpx.Response(200, json=reply))
    got = await sec.CensusGeocoderAdapter(http).geocode({"h": ("4801 Overton Ridge Blvd", "Fort Worth", "TX", "")})
    assert got == {} and "OVERTON HOLLOW" in caplog.text


@pytest.mark.parametrize("asked,found,same", [
    ("5566 W Main St", "5566 MAIN ST, FRISCO, TX", True), ("545 US Highway 46", "545 US RTE 46, TOTOWA, NJ", True),
    ("510 E Bell Rd", "550 E BELL RD", False), ("2250 Petrie Ln", "2250 PETRIE", True), ("", "1 MAIN ST", False),
])
def test_same_street(asked, found, same):
    assert sec.same_street(asked, found) is same


def test_supplemental_boxes_and_pipeline():
    html = (
        "<p>expected to generate an incremental $21.0 million of future annual gross rent. Approximately $15.6 million "
        "of this amount pertains to projects. The yield for total Active Projects is 12% based on cost. "
        "ANCHOR REPOSITIONING PROJECTS As of September 30, 2026</p>"
        + table([
            ["Hudson Mall", "359,000", "80.8%", "21.28", "Marshalls, HomeGoods (lease not commenced)"],
            ["Active Projects", "Cost", "Incurred", "Target", "Description"],
            ["Hudson Mall (Phase B)(3)", "$", "3,100", "$", "700", "2Q27", "Retenanting former Big Lots with HomeGoods"],
            ["Hudson Mall (Phase C)(3)", "900", "100", "2Q27", "Adding Bank (open)"],
            ["Total", "$", "4,000"],
            ["Hudson Mall (Phase A)", "12,600", "12,600", "2Q26", "Completed work"],
        ])
    )
    got = parse_ue_supplemental(html, "src")
    box, = got.boxes
    assert (box.vacated_tenant, box.estimated_gross_cost_usd, box.incurred_cost_usd) == ("Big Lots", 3_100_000, 700_000)
    assert box.lease_not_commenced_listed and got.project_yield == 0.12
    assert box.disclosed_as_of == date(2026, 9, 30)
    assert got.excluded == ["Hudson Mall (Phase C): Adding Bank (open)"]


def test_planned_date_columns_cannot_be_mapped():
    body = REGISTRY.portals["nyc"].model_dump()
    body["fields"]["completed_date"] = "completion_date"
    with pytest.raises(ValueError, match="planned or expiry date"):
        pt.Portal.model_validate(body)


@pytest.mark.parametrize("done,problem", [("2024-01-01", "before issue"), ("2280-01-01", "future")])
def test_bad_dates_are_quarantined_not_clamped(done, problem):
    row = {"permit_number": "1", "permittype": "BP", "status_current": "Final", "issue_date": "2025-01-01", "completed_date": done}
    got = pt.to_permit(REGISTRY.portals["austin"], row, TODAY)
    assert not got.is_valid and problem in got.warnings[0]
    assert got.completed_date == date.fromisoformat(done)


def test_absurd_epoch_date_is_quarantined():
    row = {"PermitNumber": "1", "IssuedDate": 1_700_000_000_000, "FinalDate": 127_367_856_000_000_000}
    assert not pt.to_permit(REGISTRY.portals["gilbert"], row, TODAY).is_valid


def test_nyc_tco_renewals_collapse_to_the_earliest():
    rows = [
        {"job_filing_name": "X1-I1", "c_of_o_issuance_date": "08/25/23  3:55:37 PM", "c_of_o_filing_type": "Renewal Without Change"},
        {"job_filing_name": "X1-I1", "c_of_o_issuance_date": "05/01/23  9:00:00 AM", "c_of_o_filing_type": "Initial"},
        {"job_filing_name": "X2", "c_of_o_issuance_date": "01/02/24 10:00:00 AM", "c_of_o_filing_type": "Final"}, {},
    ]
    got = pt.earliest_certificates(rows, REGISTRY.portals["nyc"].certificate_of_occupancy)
    assert {(c.project_id, c.issue_date) for c in got} == {("X1", date(2023, 5, 1)), ("X2", date(2024, 1, 2))}


async def test_socrata_radius_parcel_and_renewals():
    base = {"work_type": "Plumbing", "issued_date": "2026-01-05T00:00:00.000", "job_filing_number": "X9-I1"}
    rows = [
        {**base, "work_permit": "near", "permit_status": "Permit Issued", "latitude": "30.2001", "longitude": "-97.8801"},
        {**base, "work_permit": "near", "permit_status": "Signed-off", "issued_date": "2026-04-05T00:00:00.000", "latitude": "30.2001", "longitude": "-97.8801"},
        {**base, "work_permit": "corner", "permit_status": "Permit Issued", "latitude": "30.2016", "longitude": "-97.8782"},
        {**base, "work_permit": "far-on-parcel", "permit_status": "Permit Issued", "latitude": "30.2100", "longitude": "-97.8801", "bbl": "2036730001"},
    ]
    asked = []

    def handler(request):
        asked.append(dict(request.url.params))
        return httpx.Response(200, json=[] if "pkdm" in str(request.url) else rows)

    tracker = pt.PermitTracker(polite(handler), REGISTRY, TODAY)
    got = {p.permit_id: p for p in await tracker.permits_for(prop("nyc", parcel="2036730001"))}
    assert set(got) == {"near", "far-on-parcel"}
    assert got["near"].issue_date == date(2026, 1, 5) and got["near"].status == "FINAL"
    assert "2036730001" in asked[0]["$where"] and tracker.dropped["in the box corner, outside 180 m"] == 1


async def test_rows_without_coordinates_match_only_by_the_center_address():
    base = {"permittype": "BP", "status_current": "Active", "issue_date": "2026-01-05"}
    rows = [{**base, "permit_number": "3", "original_address1": "5 Near St", "latitude": "30.2001", "longitude": "-97.8801"},
            {**base, "permit_number": "1", "original_address1": "13435 N US 183 HWY SVRD NB UNIT 311"},
            {**base, "permit_number": "2", "original_address1": "9 Other St"}]
    asked = []

    def handler(request):
        asked.append(request.url.params["$where"])
        return httpx.Response(200, json=rows)

    tracker = pt.PermitTracker(polite(handler), REGISTRY, TODAY)
    centers = [prop("austin", prefixes=["13435 N US 183"]), prop("austin"), prop("austin", prefixes=["9 Elm"])]
    await tracker.prefetch(centers)
    found = [await tracker.permits_for(c) for c in centers]
    assert len(asked) == 1  # one request for all centers
    assert [[(p.permit_id, p.match_basis) for p in f] for f in found] == [
        [("1", "ADDRESS_NO_COORDINATES"), ("3", "RADIUS")], [("3", "RADIUS")], [("3", "RADIUS")]
    ]


async def test_failed_combined_request_is_an_error_not_zero_permits():
    tracker = pt.PermitTracker(polite(lambda r: httpx.Response(200, json=[])), REGISTRY, TODAY)
    with pytest.raises(RuntimeError, match="call prefetch first"):
        await tracker.permits_for(prop("austin"))


async def test_arcgis_envelope_filters_type_and_reads_geometry():
    def feature(num, kind):
        attrs = {"PER_NUM": num, "PER_TYPE_DESC": kind, "PERMIT_STAT": "OPEN", "PER_ISSUE_DATE": 1_760_000_000_000}
        return {"attributes": attrs, "geometry": {"x": -97.88, "y": 30.2}}

    def handler(request):
        assert request.url.params["geometryType"] == "esriGeometryEnvelope"
        return httpx.Response(200, json={"features": [feature("1", "STRUC/ELEC/PLMB/MECH"), feature("2", "RES PHOTOVOLTAIC SYSTEM")]})

    tracker = pt.PermitTracker(polite(handler), REGISTRY, TODAY)
    got, = await tracker.permits_for(prop("phoenix"))
    assert (got.permit_id, got.kind, got.distance_m) == ("1", "BUILDING", pytest.approx(0, abs=0.01))


async def test_arcgis_error_body_is_raised():
    tracker = pt.PermitTracker(polite(lambda r: httpx.Response(200, json={"error": {"code": 400}})), REGISTRY, TODAY)
    with pytest.raises(RuntimeError, match="phoenix"):
        await tracker.permits_for(prop("phoenix"))


async def test_street_mode_and_properties_without_a_portal():
    def handler(request):
        assert "PETRIE" in request.url.params["$where"]
        return httpx.Response(200, json=[{"permit_case_id": "7", "permit_type": "CU", "permit_issuance_date": "2026-02-01"}])

    tracker = pt.PermitTracker(polite(handler), REGISTRY, TODAY)
    got, = await tracker.permits_for(prop("prince_georges", lat=None, lon=None, name="Woodmore Towne Centre"))
    assert got.kind == "BUILDING"
    assert await tracker.permits_for(prop(None)) == []
    assert await tracker.permits_for(prop("austin", lat=None, lon=None)) == []


def test_no_source_pkgs_in_coverage_config():
    assert "source_pkgs" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
