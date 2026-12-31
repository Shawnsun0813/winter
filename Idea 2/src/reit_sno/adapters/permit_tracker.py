"""City permit portals: one adapter for Socrata, one for ArcGIS, both driven by municipal_portals.yaml."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from reit_sno.adapters.http import PoliteClient
from reit_sno.adapters.sec_item2_parser import same_street
from reit_sno.models import PermitApiStatus, PermitKind, PermitRecord, PermitStatus, PropertyRecord
from reit_sno.spatial import build_parcel_search_bbox, distance_m

logger = logging.getLogger(__name__)

PAGE_LIMIT = 2000


class CertificateSource(BaseModel):
    url: str
    job: str
    date: str
    filing_type: str
    parcel: str


class Portal(BaseModel):
    key: str
    platform: PermitApiStatus
    cities: list[str]
    url: str
    match_mode: Literal["point", "envelope", "street"]
    where: str | None = None
    streets: dict[str, list[str]] = Field(default_factory=dict)
    fields: dict[str, str | None]
    date_format: Literal["iso", "epoch_ms"]
    banned_date_columns: list[str]
    completed_only_when_final: bool = False
    one_request: bool = False
    exclude_type: str | None = None
    kind_rules: list[tuple[str, PermitKind]]
    status_rules: list[tuple[str, PermitStatus]]
    certificate_of_occupancy: CertificateSource | None = None

    @model_validator(mode="after")
    def _no_planned_dates(self) -> Portal:
        used = {self.fields.get("issue_date"), self.fields.get("completed_date")}
        if banned := used & set(self.banned_date_columns):
            raise ValueError(f"{self.key}: planned or expiry date mapped as a milestone: {banned}")
        return self


class PortalRegistry(BaseModel):
    lookback_start: date
    radius_m: float
    portals: dict[str, Portal]
    no_portal_notes: dict[str, str]

    def for_city(self, city: str | None, state: str) -> Portal | None:
        place = f"{city}, {state}"
        return next((p for p in self.portals.values() if place in p.cities), None)


def load_portals(path: Path) -> PortalRegistry:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["portals"] = {key: {"key": key, **body} for key, body in raw["portals"].items()}
    return PortalRegistry.model_validate(raw)


def _parse_date(value: Any, date_format: str) -> date | None:
    if value in (None, ""):
        return None
    if date_format == "epoch_ms":
        try:
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):  # a typo such as year 6006
            return date.max
    return date.fromisoformat(str(value)[:10])


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_rule(rules: Iterable[tuple[str, Any]], text: str, default: Any) -> Any:
    return next((label for pattern, label in rules if re.search(pattern, text, re.IGNORECASE)), default)


def to_permit(portal: Portal, row: dict[str, Any], today: date) -> PermitRecord:
    """Map one raw row and apply date hygiene. Bad dates quarantine the row; nothing is clamped."""

    def pick(name: str) -> Any:
        column = portal.fields.get(name)
        return row.get(column) if column else None

    raw_type, raw_status = str(pick("type") or ""), str(pick("status") or "")
    status: PermitStatus = _first_rule(portal.status_rules, raw_status, "OPEN")
    issued = _parse_date(pick("issue_date"), portal.date_format)
    completed = _parse_date(pick("completed_date"), portal.date_format)
    if portal.completed_only_when_final and status != "FINAL":
        completed = None

    problems = []
    if completed and issued and completed < issued:
        problems.append("completed_date before issue_date")
    if any(d and d > today for d in (issued, completed)):
        problems.append("date in the future")
    project = str(pick("project_id") or pick("permit_id"))
    return PermitRecord(
        portal=portal.key,
        permit_id=str(pick("permit_id")),
        project_id=project.split("-")[0] if portal.key == "nyc" else project,
        kind=_first_rule(portal.kind_rules, raw_type, "OTHER"),
        status=status,
        raw_type=raw_type,
        raw_status=raw_status,
        description=" | ".join(str(d) for d in (pick("description"), pick("description_2")) if d),
        address=str(pick("address") or ""),
        issue_date=issued,
        completed_date=completed,
        cost_usd=_float(pick("cost")),
        lat=_float(row.get("_lat", pick("lat"))),
        lon=_float(row.get("_lon", pick("lon"))),
        is_valid=not problems,
        warnings=problems,
    )


def collapse_renewals(permits: Iterable[PermitRecord]) -> list[PermitRecord]:
    """One record per permit id: earliest issue date, and FINAL if any version was finaled."""
    kept: dict[str, PermitRecord] = {}
    for permit in sorted(permits, key=lambda p: (p.issue_date or date.max, p.permit_id)):
        first = kept.setdefault(permit.permit_id, permit)
        if permit is not first and permit.status != "OPEN" and first.status != "FINAL":
            kept[permit.permit_id] = first.model_copy(update={"status": permit.status, "raw_status": permit.raw_status})
    return list(kept.values())


def earliest_certificates(rows: Iterable[dict[str, Any]], source: CertificateSource) -> list[PermitRecord]:
    """NYC renews a TCO every 90 days. Keep only the earliest certificate of each job."""
    first: dict[str, tuple[date, dict[str, Any]]] = {}
    for row in rows:
        if not row.get(source.date) or not row.get(source.job):
            continue
        issued = datetime.strptime(row[source.date].split()[0], "%m/%d/%y").date()
        job = row[source.job].split("-")[0]
        if job not in first or issued < first[job][0]:
            first[job] = (issued, row)
    return [
        PermitRecord(
            portal="nyc", permit_id=f"CO-{job}", project_id=job, kind="TCO_OR_CO", status="FINAL",
            raw_type="Certificate of Occupancy", raw_status=str(row.get(source.filing_type, "")), description="",
            address="", issue_date=issued, completed_date=issued, cost_usd=None,
            lat=_float(row.get("latitude")), lon=_float(row.get("longitude")),
        )
        for job, (issued, row) in first.items()
    ]


def parcels_of(prop: PropertyRecord) -> list[str]:
    return [p for p in (prop.apn_or_bbl or "").split(";") if p]


def confirmed_on_site(prop: PropertyRecord, permit: PermitRecord) -> bool:
    """Stricter than the 180 m circle, which can also catch neighbours."""
    if permit.match_basis in ("PARCEL", "RADIUS_AND_PARCEL", "ADDRESS_NO_COORDINATES"):
        return True
    return bool(prop.street_address and permit.address) and same_street(prop.street_address, permit.address)


def quoted(values: Iterable[str]) -> str:
    return ",".join("'" + v.replace("'", "''") + "'" for v in values)


class _PortalAdapter:
    def __init__(self, http: PoliteClient) -> None:
        self._http = http

    async def sample(self, portal: Portal, count: int = 3) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def rows_near(self, portal: Portal, prop: PropertyRecord, registry: PortalRegistry) -> list[dict[str, Any]]:
        raise NotImplementedError

    @staticmethod
    def _point_clause(portal: Portal, prop: PropertyRecord, radius_m: float, cast: str) -> str:
        west, south, east, north = build_parcel_search_bbox(prop.lon, prop.lat, radius_m)
        lat, lon = portal.fields["lat"] + cast, portal.fields["lon"] + cast
        clause = f"({lat} >= {south} AND {lat} <= {north} AND {lon} >= {west} AND {lon} <= {east})"
        if portal.fields.get("parcel") and (parcels := parcels_of(prop)):
            clause = f"({clause} OR {portal.fields['parcel']} IN ({quoted(parcels)}))"
        return clause


class SocrataPermitAdapter(_PortalAdapter):
    async def sample(self, portal: Portal, count: int = 3) -> list[dict[str, Any]]:
        params = {"$limit": count, "$order": f"{portal.fields['issue_date']} DESC NULL LAST"}
        return (await self._http.get(portal.url, params)).json()

    async def rows_near(self, portal: Portal, prop: PropertyRecord, registry: PortalRegistry) -> list[dict[str, Any]]:
        if portal.match_mode == "street":
            column = f"upper({portal.fields['address']})"
            place = " OR ".join(f"{column} like '%{s}%'" for s in portal.streets.get(prop.property_name, []))
            if not place:
                return []
        else:
            place = self._point_clause(portal, prop, registry.radius_m, "::number")
        clauses = [f"({place})", f"{portal.fields['issue_date']} >= '{registry.lookback_start}'", portal.where]
        params = {"$where": " AND ".join(c for c in clauses if c), "$limit": PAGE_LIMIT}
        rows = (await self._http.get(portal.url, params)).json()
        if len(rows) == PAGE_LIMIT:
            logger.warning("%s: page limit reached for %s, some permits are missing", portal.key, prop.property_id)
        return rows

    async def rows_for_centers(
        self, portal: Portal, props: list[PropertyRecord], registry: PortalRegistry
    ) -> list[dict[str, Any]]:
        """One request for every center of a portal that throttles repeated requests.

        It also asks for rows published with no coordinates (39% of Austin commercial permits), by street address.
        """
        places = [self._point_clause(portal, p, registry.radius_m, "::number") for p in props if p.lat is not None]
        if prefixes := sorted({x for p in props for x in p.permit_address_prefixes}):
            street = " OR ".join(f"starts_with({portal.fields['address']}, '{x}')" for x in prefixes)
            places.append(f"({portal.fields['lat']} IS NULL AND ({street}))")
        clauses = [portal.where, f"{portal.fields['issue_date']} >= '{registry.lookback_start}'", f"({' OR '.join(places)})"]
        params = {"$where": " AND ".join(c for c in clauses if c), "$limit": PAGE_LIMIT}
        rows = (await self._http.get(portal.url, params, timeout=10)).json()
        if len(rows) == PAGE_LIMIT:
            logger.warning("%s: page limit reached, some permits are missing", portal.key)
        return rows

    async def certificates(self, source: CertificateSource, parcels: list[str]) -> list[PermitRecord]:
        if not parcels:
            return []
        params = {"$where": f"{source.parcel} in({quoted(parcels)})", "$limit": PAGE_LIMIT}
        return earliest_certificates((await self._http.get(source.url, params)).json(), source)


class ArcGisPermitAdapter(_PortalAdapter):
    async def _query(self, portal: Portal, params: dict[str, Any]) -> list[dict[str, Any]]:
        base = {"outFields": "*", "f": "json", "outSR": 4326}
        body = (await self._http.get(f"{portal.url}/query", {**base, **params})).json()
        if "error" in body:
            raise RuntimeError(f"{portal.key}: {body['error']}")
        if body.get("exceededTransferLimit") and "resultRecordCount" not in params:
            logger.warning("%s: transfer limit reached, some permits are missing", portal.key)
        return [
            {**f["attributes"], **({"_lon": f["geometry"]["x"], "_lat": f["geometry"]["y"]} if f.get("geometry") else {})}
            for f in body["features"]
        ]

    async def sample(self, portal: Portal, count: int = 3) -> list[dict[str, Any]]:
        where = f"{portal.fields['issue_date']} >= DATE '2026-01-01'"
        return await self._query(portal, {"where": where, "resultRecordCount": count})

    async def rows_near(self, portal: Portal, prop: PropertyRecord, registry: PortalRegistry) -> list[dict[str, Any]]:
        since = f"{portal.fields['issue_date']} >= DATE '{registry.lookback_start}'"
        if portal.match_mode == "point":
            place = self._point_clause(portal, prop, registry.radius_m, "")
            return await self._query(portal, {"where": f"{since} AND {place}"})
        west, south, east, north = build_parcel_search_bbox(prop.lon, prop.lat, registry.radius_m)
        return await self._query(portal, {
            "where": since, "geometry": f"{west},{south},{east},{north}", "geometryType": "esriGeometryEnvelope",
            "inSR": 4326, "spatialRel": "esriSpatialRelIntersects",
        })


class PermitTracker:
    """Routes each property to its portal and returns cleaned permits inside the 180 m radius or on its parcel."""

    def __init__(self, http: PoliteClient, registry: PortalRegistry, today: date) -> None:
        self._registry = registry
        self._today = today
        self._socrata = SocrataPermitAdapter(http)
        self._arcgis = ArcGisPermitAdapter(http)
        self.dropped: Counter[str] = Counter()
        self._prefetched: dict[str, list[dict[str, Any]]] = {}

    async def prefetch(self, props: Iterable[PropertyRecord]) -> None:
        """Call once before permits_for. Loads the portals marked one_request."""
        for key, portal in self._registry.portals.items():
            if portal.one_request and (centers := [p for p in props if p.permit_portal == key]):
                self._prefetched[key] = await self._socrata.rows_for_centers(portal, centers, self._registry)

    def _prefetched_rows(self, portal: Portal, prop: PropertyRecord) -> list[dict[str, Any]]:
        west, south, east, north = build_parcel_search_bbox(prop.lon, prop.lat, self._registry.radius_m)
        starts = tuple(prop.permit_address_prefixes)
        rows = []
        for row in self._prefetched[portal.key]:
            lat, lon = _float(row.get(portal.fields["lat"])), _float(row.get(portal.fields["lon"]))
            if lat is None or lon is None:
                if str(row.get(portal.fields["address"])).startswith(starts):
                    rows.append(row)
            elif south <= lat <= north and west <= lon <= east:
                rows.append(row)
        return rows

    def adapter(self, portal: Portal) -> SocrataPermitAdapter | ArcGisPermitAdapter:
        return self._socrata if portal.platform == "OPEN_REST_SOCRATA" else self._arcgis

    async def permits_for(self, prop: PropertyRecord) -> list[PermitRecord]:
        portal = self._registry.portals.get(prop.permit_portal or "")
        if portal is None or (portal.match_mode != "street" and prop.lat is None):
            return []
        if portal.one_request:
            if portal.key not in self._prefetched:
                raise RuntimeError(f"{portal.key}: no rows loaded, call prefetch first or see its error")
            rows = self._prefetched_rows(portal, prop)
        else:
            rows = await self.adapter(portal).rows_near(portal, prop, self._registry)
        starts = tuple(prop.permit_address_prefixes)
        parcel_field = portal.fields.get("parcel")
        on_parcel = set(parcels_of(prop))
        kept = []
        for row in rows:
            permit = to_permit(portal, row, self._today)
            if portal.exclude_type and re.search(portal.exclude_type, permit.raw_type, re.IGNORECASE):
                self.dropped["not a commercial construction permit"] += 1
                continue
            if portal.match_mode == "street":
                permit = permit.model_copy(update={"match_basis": "STREET"})
            else:
                has_point = permit.lat is not None and permit.lon is not None
                away = distance_m(prop.lon, prop.lat, permit.lon, permit.lat) if has_point else None
                near = away is not None and away <= self._registry.radius_m
                parcel = str(row.get(parcel_field)) in on_parcel
                by_address = not has_point and permit.address.startswith(starts)
                if not (near or parcel or by_address):
                    self.dropped["in the box corner, outside 180 m"] += 1
                    continue
                basis = "RADIUS_AND_PARCEL" if near and parcel else "RADIUS" if near else "PARCEL" if parcel else "ADDRESS_NO_COORDINATES"
                permit = permit.model_copy(update={"distance_m": away, "match_basis": basis})
            for problem in permit.warnings:
                self.dropped[f"quarantined: {problem}"] += 1
            kept.append(permit.model_copy(update={"property_id": prop.property_id}))
        if portal.certificate_of_occupancy:
            certificates = await self._socrata.certificates(portal.certificate_of_occupancy, parcels_of(prop))
            kept += [c.model_copy(update={"property_id": prop.property_id}) for c in certificates]
        return collapse_renewals(kept)
