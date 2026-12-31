"""SEC EDGAR filings, 10-K Item 2 property tables, and the US Census batch geocoder."""

from __future__ import annotations

import csv
import io
import logging
import re
import warnings
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from reit_sno.adapters.http import PoliteClient

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
logger = logging.getLogger(__name__)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{name}"
CENSUS_BATCH_URL = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
CENSUS_SINGLE_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
BENCHMARK = "Public_AR_Current"

FOOTNOTE = re.compile(r"(\s*\(\d+\))+\s*$")
LEASE_NOTE = re.compile(r"\s*\((?:ground |building |and )*leased through \d{4}\)", re.IGNORECASE)
STREET_FILLER = set("N S E W NE NW SE SW NORTH SOUTH EAST WEST ST STREET RD ROAD AVE AVENUE BLVD DR DRIVE LN LANE HWY HIGHWAY PKWY FWY US STATE ROUTE RTE".split())
NUMBER_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}


def same_street(asked: str, found: str) -> bool:
    """True when both have the same house number and the found one keeps every distinctive street word."""
    a, b = (re.findall(r"[A-Z0-9]+", s.upper().split(",")[0]) for s in (asked, found))
    return bool(a and b) and a[0] == b[0] and set(a[1:]) - STREET_FILLER <= set(b[1:])


@dataclass(frozen=True)
class Filing:
    cik: str
    form: str
    accession: str
    filed: date
    period: str
    document: str
    items: str

    @property
    def url(self) -> str:
        return ARCHIVE_URL.format(cik=int(self.cik), accession=self.accession.replace("-", ""), name=self.document)


@dataclass(frozen=True)
class Item2Property:
    name: str
    location: str
    gla_sqft: float | None
    is_land: bool = False


class SecEdgarAdapter:
    def __init__(self, http: PoliteClient, user_agent: str, cache_dir: Path) -> None:
        self._http = http
        self._headers = {"User-Agent": user_agent}
        self._cache = cache_dir

    async def filings(self, cik: str) -> list[Filing]:
        payload = (await self._http.get(SUBMISSIONS_URL.format(cik=cik), headers=self._headers)).json()
        recent = payload["filings"]["recent"]
        return [
            Filing(cik, form, accession, date.fromisoformat(filed), period, document, items)
            for form, accession, filed, period, document, items in zip(
                recent["form"], recent["accessionNumber"], recent["filingDate"],
                recent["reportDate"], recent["primaryDocument"], recent["items"],
            )
        ]

    async def latest(self, cik: str, form: str, item: str = "") -> Filing:
        """Newest filing of exactly this form. Amendments such as 10-K/A have no Item 2 and are skipped."""
        matches = [f for f in await self.filings(cik) if f.form == form and item in f.items]
        if not matches:
            raise LookupError(f"no {form} filing with item {item!r} for CIK {cik}")
        return max(matches, key=lambda f: f.filed)

    async def document(self, filing: Filing, name: str | None = None) -> str:
        """Filed documents never change, so a cached copy is always valid."""
        name = name or filing.document
        cached = self._cache / f"{filing.accession}_{name}"
        if cached.exists():
            return cached.read_text(encoding="utf-8")
        url = ARCHIVE_URL.format(cik=int(filing.cik), accession=filing.accession.replace("-", ""), name=name)
        text = decode((await self._http.get(url, headers=self._headers)).content)
        self._cache.mkdir(parents=True, exist_ok=True)
        cached.write_text(text, encoding="utf-8")
        return text

    async def exhibit_name(self, filing: Filing, pattern: str) -> str:
        url = ARCHIVE_URL.format(cik=int(filing.cik), accession=filing.accession.replace("-", ""), name="index.json")
        listing = (await self._http.get(url, headers=self._headers)).json()["directory"]["item"]
        for entry in listing:
            if re.search(pattern, entry["name"], re.IGNORECASE):
                return entry["name"]
        raise LookupError(f"no exhibit matching {pattern!r} in {filing.accession}")


def decode(raw: bytes) -> str:
    """Older EDGAR documents are Windows-1252 without saying so."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def table_rows(html: str) -> list[list[str]]:
    """Every table row in document order, with empty and lone-symbol cells removed."""
    rows = []
    for tr in BeautifulSoup(html, "lxml").find_all("tr"):
        cells = [clean(td.get_text(" ")) for td in tr.find_all(["td", "th"])]
        rows.append([c for c in cells if c not in ("", "$", "%", ")")])
    return [r for r in rows if r]


def _number(text: str) -> float | None:
    digits = re.sub(r"[^\d.]", "", text)
    return float(digits) if digits else None


def normalise_name(raw: str) -> str:
    return clean(FOOTNOTE.sub("", LEASE_NOTE.sub("", FOOTNOTE.sub("", raw))))


def parse_wsr_item2(html: str) -> list[Item2Property]:
    """WSR columns: name, metro area, year built, GLA. Land parcels follow under their own heading."""
    found: dict[str, Item2Property] = {}
    active = land = False
    for row in table_rows(html):
        head = row[0]
        if head.startswith("Whitestone Properties:"):
            active = True
        elif active and head.startswith("Land Held for Development"):
            land = True
        elif active and head.startswith("Grand Total"):
            break
        elif active and len(row) >= 4 and re.fullmatch(r"\d{4}|N/A", row[2]):
            name = normalise_name(head)
            key = f"{name} (land)" if land and name in found else name
            found[key] = Item2Property(key, row[1], None if land else _number(row[3]), land)
    return list(found.values())


def parse_ue_item2(html: str) -> list[Item2Property]:
    """UE columns: name, square feet, percent leased, rent, tenants. State names are heading rows."""
    found: dict[str, Item2Property] = {}
    active, state = False, ""
    for row in table_rows(html):
        head = row[0]
        if head.startswith("RETAIL PORTFOLIO"):
            active = True
        elif active and head.startswith("Total Urban Edge"):
            break
        elif active and len(row) == 1 and head.endswith(":"):
            state = head.rstrip(":")
        elif active and len(row) >= 4 and not head.startswith(("Total", "Property")):
            if re.fullmatch(r"[\d,]{4,}", row[1]):
                name = normalise_name(head)
                found[name] = Item2Property(name, state, _number(row[1]))
    return list(found.values())


def stated_property_count(ticker: str, html: str) -> int:
    """The count the filing states in words, used to prove no row was lost while parsing."""
    text = clean(BeautifulSoup(html, "lxml").get_text(" "))
    if ticker == "WSR":
        return int(re.search(r"wholly-owned (\d+) commercial properties", text).group(1))
    centers, outlets, malls = re.search(
        r"comprised of (\d+) shopping centers, (\w+) outlet centers? and (\w+) malls?", text
    ).groups()
    return int(centers) + NUMBER_WORDS[outlets] + NUMBER_WORDS[malls]


ITEM2_PARSERS = {"WSR": parse_wsr_item2, "UE": parse_ue_item2}


class CensusGeocoderAdapter:
    """Addresses in, (lon, lat, method) out. Unmatched rows are logged and left out."""

    def __init__(self, http: PoliteClient) -> None:
        self._http = http

    async def geocode(
        self, addresses: dict[str, tuple[str, str, str, str]], skip_retry: frozenset[str] = frozenset()
    ) -> dict[str, tuple[float, float, str]]:
        """Input maps an id to (street, city, state, zip). Ids in skip_retry already have a parcel centroid."""
        if not addresses:
            return {}
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        for key, parts in addresses.items():
            writer.writerow([key, *parts])
        response = await self._http.request(
            "POST", CENSUS_BATCH_URL, data={"benchmark": BENCHMARK},
            files={"addressFile": ("addresses.csv", buffer.getvalue(), "text/csv")},
        )
        located = self._parse_batch(response.text)
        for key in sorted(addresses.keys() - located.keys() - skip_retry):
            if point := await self._single(", ".join(p for p in addresses[key] if p)):
                located[key] = (*point, "CENSUS_SINGLE")
            else:
                logger.warning("census geocoder found no match for %s: %s", key, addresses[key])
        return located

    @staticmethod
    def _parse_batch(text: str) -> dict[str, tuple[float, float, str]]:
        located = {}
        for row in csv.reader(io.StringIO(text)):
            if len(row) >= 6 and row[2] == "Match":
                lon, lat = map(float, row[5].split(","))
                located[row[0]] = (lon, lat, "CENSUS_BATCH")
        return located

    async def _single(self, one_line: str) -> tuple[float, float] | None:
        params = {"address": one_line, "benchmark": BENCHMARK, "format": "json"}
        matches = (await self._http.get(CENSUS_SINGLE_URL, params)).json()["result"]["addressMatches"]
        for match in matches:  # the service also offers sound-alikes, such as Overton Hollow for Overton Ridge
            if same_street(one_line, match["matchedAddress"]):
                return match["coordinates"]["x"], match["coordinates"]["y"]
            logger.warning("census offered %s for %s, rejected", match["matchedAddress"], one_line)
        return None
