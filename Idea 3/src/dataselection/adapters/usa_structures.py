"""Layer 3a: FEMA / ORNL / USGS USA Structures footprints (CC BY 4.0). The only footprint source permitted here."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
from shapely.geometry import shape

from dataselection.adapters.arcgis import ArcGisLayer

FIELDS = ["BUILD_ID", "UUID", "OCC_CLS", "PRIM_OCC", "HEIGHT", "SQFEET", "PROP_ADDR", "PROP_CITY", "SOURCE", "IMAGE_DATE"]


class UsaStructuresAdapter:
    source = "FEMA / ORNL / USGS USA Structures (CC BY 4.0)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], query: dict[str, Any]):
        self.layer = ArcGisLayer(client, cfg["url"], query["chunk_size"], query["max_concurrency"])
        self.warehouse_occupancies = set(cfg["warehouse_occupancies"])

    async def fetch_buildings(self, bbox: Sequence[float], min_sqft: float, max_sqft: float) -> list[dict[str, Any]]:
        """Pre-filter on the published area with 5 % slack; exact projected area is computed by the engine."""
        where = f"SQFEET >= {min_sqft * 0.95:g} AND SQFEET <= {max_sqft * 1.05:g}"
        out = []
        for row in await self.layer.fetch(await self.layer.object_ids(where, bbox), FIELDS):
            p = row["properties"]
            occupancy = f"{p.get('OCC_CLS')}/{p.get('PRIM_OCC')}"
            out.append({
                "structure_id": f"USAS-{p['BUILD_ID']}", "geometry": shape(row["geometry"]), "occupancy": occupancy,
                "is_warehouse_class": occupancy in self.warehouse_occupancies,
                "height_attr_m": p.get("HEIGHT"),  # published in METRES (live field alias "Height (meters)")
            })
        return out
