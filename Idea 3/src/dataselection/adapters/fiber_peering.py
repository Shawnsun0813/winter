"""Layer 2: PeeringDB facilities (zero-key REST, cached locally to respect the acceptable-use policy)."""

from __future__ import annotations

from typing import Any

import httpx

from dataselection.adapters.http import JsonCache, request_json


class PeeringDbAdapter:
    source = "PeeringDB public REST API (/api/fac, /api/netfac)"

    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], cache: JsonCache):
        self.client, self.cfg, self.cache = client, cfg, cache

    async def _get(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        async def fetch() -> list[dict[str, Any]]:
            return (await request_json(self.client, "GET", f"{self.cfg['url']}/{path}", params=params))["data"]

        return await self.cache.get(f"peeringdb_{path}_" + "_".join(map(str, params.values())), fetch)

    async def core_facilities(self) -> list[dict[str, Any]]:
        """Carrier hotels: facilities hosting several exchanges and many networks."""
        lon0, lat0, lon1, lat1 = self.cfg["search_bbox"]
        rows = await self._get("fac", {
            "country": "US", "latitude__gte": lat0, "latitude__lte": lat1, "longitude__gte": lon0, "longitude__lte": lon1,
        })
        return [
            {"id": f"pdb-fac-{r['id']}", "fac_id": r["id"], "name": r["name"], "city": r["city"], "lat": r["latitude"],
             "lon": r["longitude"], "ix_count": r["ix_count"], "net_count": r["net_count"]}
            for r in rows
            if r["latitude"] is not None and r["longitude"] is not None
            and r["ix_count"] >= self.cfg["core_min_ix_count"] and r["net_count"] >= self.cfg["core_min_net_count"]
        ]

    async def network_count(self, fac_id: int) -> int:
        return len(await self._get("netfac", {"fac_id": fac_id}))
