"""Layer 1: LOAD hosting capacity only. Generation / PV columns are blocked before any request is sent."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Any

import httpx
from shapely.geometry import shape

from dataselection.adapters.arcgis import ArcGisLayer

logger = logging.getLogger(__name__)


class GenerationFieldError(ValueError):
    """Raised when a generation / PV capacity layer or column would be used as load capacity."""


class UtilityIcaAdapter:
    def __init__(self, client: httpx.AsyncClient, cfg: dict[str, Any], query: dict[str, Any], forbidden_pattern: str):
        self.cfg, self._forbidden = cfg, re.compile(forbidden_pattern, re.IGNORECASE)
        self._client, self._query = client, query
        self.layer = self._layer(cfg["load_layer_id"])
        self.source = f"{cfg['display_name']} Load ICA ({cfg['feature_server']}/{cfg['load_layer_id']})"
        self.assert_load_only([cfg["load_field"], *cfg["extra_fields"]])

    def _layer(self, layer_id: int) -> ArcGisLayer:
        return ArcGisLayer(
            self._client, f"{self.cfg['feature_server']}/{layer_id}", self._query["chunk_size"], self._query["max_concurrency"]
        )

    def assert_load_only(self, names: Sequence[str]) -> None:
        bad = [n for n in names if self._forbidden.search(n)]
        if bad:
            raise GenerationFieldError(f"generation/PV fields are forbidden: {bad}")

    async def inspect(self) -> dict[str, Any]:
        """Verify the live schema: layer is not a generation layer and the load field exists."""
        meta = await self.layer.metadata()
        name, fields = meta["name"], [f["name"] for f in meta["fields"]]
        if re.search(r"generation|\bpv\b|solar", name, re.IGNORECASE):
            raise GenerationFieldError(f"layer '{name}' is a generation/PV layer")
        if self.cfg["load_field"] not in fields:
            raise KeyError(f"{self.cfg['load_field']} not in live schema of '{name}': {fields}")
        return {
            "utility": self.cfg["display_name"],
            "url": self.layer.url,
            "layer_name": name,
            "load_field": self.cfg["load_field"],
            "load_field_type": next(f["type"] for f in meta["fields"] if f["name"] == self.cfg["load_field"]),
            "fields": fields,
            "excluded_generation_fields": [f for f in fields if self._forbidden.search(f)],
            "max_record_count": meta.get("maxRecordCount"),
        }

    async def fetch_sections(self, bbox: Sequence[float], min_mw: float) -> list[dict[str, Any]]:
        """Three-phase line sections at or above ``min_mw`` of LOAD capacity, with geometry in EPSG:4326."""
        c, scale = self.cfg, self.cfg["load_field_to_mw"]
        where = c["base_where"]
        if not c.get("load_field_is_text"):
            where = f"({where}) AND {c['load_field']} >= {min_mw / scale:g}"
        ids = await self.layer.object_ids(where, bbox)
        names = list(dict.fromkeys([c["feeder_id_field"], c["feeder_name_field"], c["voltage_field"], c["load_field"], *c["extra_fields"]]))
        out = []
        for row in await self.layer.fetch(ids, names):
            p, raw = row["properties"], row["properties"].get(c["load_field"])
            if raw in (None, "") or row["geometry"] is None or float(raw) * scale < min_mw:
                continue
            out.append({
                "feeder_id": str(p[c["feeder_id_field"]]), "feeder_name": str(p[c["feeder_name_field"]]),
                "voltage_kv": p.get(c["voltage_field"]), "section_load_mw": float(raw) * scale,
                "geometry": shape(row["geometry"]), "attributes": {k: p.get(k) for k in c["extra_fields"]},
            })
        return out

    async def fetch_limits(self, table_key: str, feeder_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Feeder- or bank-level LOAD capacity per feeder; the lowest row wins when a feeder has several."""
        t = self.cfg.get(table_key)
        if not t or not feeder_ids:
            return {}
        self.assert_load_only([t["load_field"], *t["extra_fields"]])
        quoted = ",".join("'" + f.replace("'", "''") + "'" for f in sorted(set(feeder_ids)))
        layer = self._layer(t["id"])
        ids = await layer.object_ids(f"{t['feeder_id_field']} IN ({quoted})")
        out: dict[str, dict[str, Any]] = {}
        for row in await layer.fetch(ids, [t["feeder_id_field"], t["load_field"], *t["extra_fields"]], geometry=False):
            p = row["properties"]
            mw, fid = p.get(t["load_field"]), str(p[t["feeder_id_field"]])
            if mw is not None and (fid not in out or mw < out[fid]["load_mw"]):
                out[fid] = {"load_mw": float(mw), **{k: p.get(k) for k in t["extra_fields"]}}
        return out
