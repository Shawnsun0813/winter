"""P1 zoning check: which district a building sits in (city GIS), and what the YAML rule table says about it.

Flags only. Any failure returns status ``unknown`` with a warning and never stops the P0 run.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from dataselection.adapters.http import SourceError, request_json

logger = logging.getLogger(__name__)
UNKNOWN = {"status": "unknown", "permit": "", "verification": "NONE", "checked": "", "source": "", "note": ""}


class ZoningGisAdapter:
    source = "City GIS zoning layers (Milpitas, San Leandro, Fremont, Sunnyvale, San Jose)"

    def __init__(self, client: httpx.AsyncClient, cities: dict[str, Any]):
        self.client, self.cities = client, cities

    async def district(self, city: str, building: BaseGeometry) -> tuple[str, float]:
        """(district code, share of the footprint inside it) for the district covering most of the building."""
        cfg = self.cities[city]
        data = await request_json(self.client, "GET", f"{cfg['layer']}/query", params={
            "f": "geojson", "geometry": ",".join(map(str, building.bounds)), "geometryType": "esriGeometryEnvelope", "inSR": 4326,
            "outSR": 4326, "spatialRel": "esriSpatialRelIntersects", "outFields": cfg["field"],
        })
        shares: dict[str, float] = {}
        for f in data["features"]:
            code = str(f["properties"][cfg["field"]] or "").strip()
            shares[code] = shares.get(code, 0.0) + shape(f["geometry"]).buffer(0).intersection(building).area / building.area
        if not shares or max(shares.values()) == 0:
            raise SourceError(f"{city}: no zoning district covers this building")
        code = max(shares, key=shares.__getitem__)
        return code, min(1.0, shares[code])

    async def check(self, place: str, building: BaseGeometry) -> dict[str, Any]:
        city = place.split(",")[0].strip()
        out = {"city": city, "district": "", "share": 0.0, **UNKNOWN, "warnings": []}
        if city not in self.cities:
            out["warnings"].append(f"ZONING_UNKNOWN: no zoning source is configured for '{city or 'unknown place'}'.")
        else:
            try:
                out["district"], out["share"] = await self.district(city, building)
            except (SourceError, httpx.HTTPError, KeyError, ValueError) as e:
                out["warnings"].append(f"ZONING_UNKNOWN: the {city} zoning map could not be read ({type(e).__name__}).")
            else:
                rule = self.cities[city]["rules"].get(out["district"])
                if rule:
                    out.update(rule)
                else:
                    out["warnings"].append(f"ZONING_UNKNOWN: no rule is recorded for {city} district '{out['district']}'.")
        if out["share"] and out["share"] < 0.99:
            out["warnings"].append(f"ZONING_SPLIT: only {out['share']:.2f} of the footprint is in district {out['district']}.")
        if out["status"] == "not_allowed":
            out["warnings"].append(f"ZONING_CONFLICT: data centers are not allowed in {city} district {out['district']}.")
        if out["verification"] == "SECONDARY":
            out["warnings"].append(f"ZONING_SECONDARY_SOURCE: the {city} rule comes from a secondary source; get it in writing from the city.")
        for w in out["warnings"]:
            logger.warning(w)
        return out
