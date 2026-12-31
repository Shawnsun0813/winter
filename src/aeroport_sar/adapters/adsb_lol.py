"""Boeing hub flights from the open adsb.lol archive, read through small HTTP Range slices.

Each archive day is a 1 to 4 GB tar that must never be downloaded. Inside sit 48 half-hour position files, and each
one opens with a full picture of every aircraft in the air, callsigns included. This adapter reads only that opening
picture, so a day costs about 7 to 13 MB. Every read is counted against a hard per-day payload cap.
"""
from __future__ import annotations

import asyncio
import gzip
import io
import json
import logging
import math
import re
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

from orbital_core.geometry import compute_distance_km
from orbital_core.http_client import describe_error, request

logger = logging.getLogger(__name__)
ATTRIBUTION = "adsb.lol globe_history archive (ODbL 1.0)"
ASSET = "https://github.com/adsblol/globe_history_{y}/releases/download/{tag}/{tag}.tar"
TAGS = ("prod-0", "prod-0tmp", "staging-0")
BLOCK = 512
KM_PER_DEGREE = 111.0  # slightly low, so the quick box always covers the exact circle
MARKER = 0x0E7F7C9D  # starts each 10-second slice in a readsb position file
IS_CALLSIGN = 1 << 30
ON_GROUND = -123  # altitude code
RECORD = np.dtype([("hex", "<u4"), ("lat", "<i4"), ("lon", "<i4"), ("alt", "<i2"), ("gs", "<i2")])
TYPES_URL = "https://github.com/wiedehopf/tar1090-db/raw/csv/aircraft.csv.gz"
TYPES_ATTRIBUTION = "Aircraft types: Mictronics database via wiedehopf/tar1090-db"
COLUMNS = ["time_utc", "hex", "callsign", "lat", "lon", "alt_ft", "on_ground"]


class PayloadCapExceeded(RuntimeError):
    """The next read would push one archive day over its cap."""


class NotAPartialReply(RuntimeError):
    """The server offered a whole file instead of the requested slice."""


@dataclass
class DaySnapshots:
    day: date
    available: bool
    rows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLUMNS))
    snapshots_read: int = 0
    payload_bytes: int = 0
    warnings: list[str] = field(default_factory=list)


def parse_header(block: bytes) -> tuple[str, int] | None:
    """(name, size) when the 512 bytes are a tar header."""
    if len(block) < BLOCK or block[257:262] != b"ustar":
        return None
    return block[:100].split(b"\0")[0].decode("latin1"), int(block[124:136].split(b"\0")[0].strip() or b"0", 8)


def parse_first_snapshot(compressed: bytes) -> pd.DataFrame:
    """Positions and callsigns in the first 10-second slice of a gzip position file, cut short or not."""
    raw = zlib.decompressobj(31).decompress(compressed)
    table = np.frombuffer(raw[: len(raw) // RECORD.itemsize * RECORD.itemsize], RECORD)
    marks = np.flatnonzero(table["hex"] == MARKER)
    if not marks.size:
        raise ValueError("no time marker in position file")
    if marks.size == 1:
        logger.warning("opening picture cut short: raise snapshot_bytes")
    head = table[marks[0]]
    when = datetime.fromtimestamp(((int(head["lat"]) & 0xFFFFFFFF) * 2**32 + (int(head["lon"]) & 0xFFFFFFFF)) / 1000, timezone.utc)
    body = table[marks[0] + 1 : marks[1] if marks.size > 1 else len(table)]
    named = body["lat"] >= IS_CALLSIGN
    signs = {
        int(r["hex"]) & 0xFFFFFF: r.tobytes()[8:16].decode("latin1").strip("\0 ") for r in body[named]
    }
    spots = body[~named]
    icao = (spots["hex"] & 0xFFFFFF).astype(int)
    return pd.DataFrame(
        {
            "time_utc": when, "hex": icao, "callsign": [signs.get(h, "") for h in icao],
            "lat": spots["lat"] / 1e6, "lon": spots["lon"] / 1e6,
            "alt_ft": np.where(spots["alt"] == ON_GROUND, 0, spots["alt"].astype(int) * 25),
            "on_ground": spots["alt"] == ON_GROUND,
        }
    )[COLUMNS]


class _Archive:
    """One day's tar, split over one or more files, read by offset under a byte cap."""

    def __init__(self, client: httpx.AsyncClient, cap_bytes: int):
        self.client, self.cap, self.used, self.parts = client, cap_bytes, 0, []

    async def _slice(self, url: str, start: int, stop: int) -> tuple[bytes, int, str]:
        want = stop - start
        if self.used + want > self.cap:
            raise PayloadCapExceeded(f"{self.used + want} bytes would pass the {self.cap} byte cap")
        self.used += want  # booked before the call, so parallel reads cannot overshoot together
        for attempt in range(4):
            try:
                async with self.client.stream("GET", url, headers={"Range": f"bytes={start}-{stop - 1}"}) as reply:
                    if reply.status_code == 200:
                        raise NotAPartialReply("server ignored the Range header; nothing was read")
                    if reply.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                        raise httpx.ReadError("retry")
                    reply.raise_for_status()
                    size = int(reply.headers["content-range"].split("/")[1])
                    return await reply.aread(), size, str(reply.url)
            except httpx.TransportError:
                if attempt == 3:
                    raise
                await asyncio.sleep(2.0 * (attempt + 1))
        raise AssertionError("unreachable")

    async def open(self, day: date) -> bool:
        for tag in (f"v{day:%Y.%m.%d}-planes-readsb-{t}" for t in TAGS):
            base = ASSET.format(y=day.year, tag=tag)
            for suffixes in ((".aa", ".ab", ".ac"), ("",)):
                for suffix in suffixes:
                    try:
                        _, size, final = await self._slice(base + suffix, 0, BLOCK)
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code != 404:
                            raise
                        break
                    self.parts.append((final, size))
                if self.parts:
                    self.size = sum(s for _, s in self.parts)
                    return True
        return False

    async def read(self, offset: int, length: int) -> bytes:
        out = b""
        for url, size in self.parts:
            if length > 0 and offset < size:
                stop = min(offset + length, size)
                out += (await self._slice(url, offset, stop))[0]
                length -= stop - offset
                offset = 0
            else:
                offset -= size if offset >= size else 0
        return out

    async def next_header(self, offset: int, length: int) -> tuple[int, str, int] | None:
        """First tar header at or after an offset, within length bytes."""
        offset = offset // BLOCK * BLOCK
        chunk = await self.read(offset, length)
        for i in range(0, len(chunk) - BLOCK + 1, BLOCK):
            found = parse_header(chunk[i : i + BLOCK])
            if found:
                return offset + i, *found
        return None

    async def walk(self, offset: int, limit: int, stop_at: str | None = None) -> list[tuple[str, int, int]]:
        """Hop from header to header, reading 512 bytes each: [(name, offset, size)]."""
        found = []
        while len(found) < limit and offset + BLOCK <= self.size:
            head = parse_header(await self.read(offset, BLOCK))
            if head is None:
                break
            found.append((head[0], offset, head[1]))
            if stop_at and head[0].startswith(stop_at):
                break
            offset += BLOCK + (head[1] + BLOCK - 1) // BLOCK * BLOCK
        return found

    async def position_files(self) -> dict[int, tuple[int, int]]:
        """{half-hour slot 0..47: (data offset, size)}. They sit before or after the per-aircraft traces."""
        pick = lambda entries: {
            int(m[1]): (off + BLOCK, size) for name, off, size in entries if (m := re.search(r"heatmap/(\d\d)\.bin", name))
        }
        front = await self.walk(0, 80, stop_at="./traces")
        if pick(front) or not front:
            return pick(front)
        low, high = front[-1][1], self.size - 2 * BLOCK
        while high - low > 400_000:  # find where the traces stop
            middle = (low + high) // 2
            hit = await self.next_header(middle, 131_072) or await self.next_header(middle + 300_000, 131_072)
            if hit and "traces" in hit[1]:
                low = max(hit[0], middle)
            else:
                high = middle
        hit = await self.next_header(max(low - 200_000, 0), 900_000)
        return pick(await self.walk(hit[0], 400)) if hit else {}


class AdsbLolAdapter:
    def __init__(self, client: httpx.AsyncClient, config: dict[str, Any], hubs: list[dict[str, Any]], cache_dir: Path | None = None):
        self.client, self.cfg, self.hubs, self.cache_dir = client, config, hubs, cache_dir
        self._days = asyncio.Semaphore(int(config["parallel_days"]))

    def _keep(self, table: pd.DataFrame) -> pd.DataFrame:
        """Boeing callsigns anywhere, plus every sighting of any aircraft seen on or near a hub's field."""
        table = table[table.lat.abs() <= 90]
        near = pd.Series(False, index=table.index)
        for hub in self.hubs:
            degrees = float(hub["field_radius_km"]) / KM_PER_DEGREE
            box = (table.lat - hub["lat"]).abs().lt(degrees) & (table.lon - hub["lon"]).abs().lt(degrees / math.cos(math.radians(hub["lat"])))
            for i in table.index[box & (table.on_ground | table.alt_ft.le(hub["elevation_ft"] + float(self.cfg["low_height_ft"])))]:
                r = table.loc[i]
                near.at[i] = compute_distance_km(r.lon, r.lat, hub["lon"], hub["lat"]) <= float(hub["field_radius_km"])
        wanted = set(table.hex[near]) | set(table.hex[table.callsign.str.match(r"BOE\d")])
        return table[table.hex.isin(wanted)].sort_values(["hex", "time_utc"]).reset_index(drop=True)

    async def fetch_day(self, day: date) -> DaySnapshots:
        start = date.fromisoformat(str(self.cfg["archive_start"]))
        if day < start:
            return DaySnapshots(day, False, warnings=[f"before_archive_start: {day} is earlier than {start}, nothing requested"])
        cache = self.cache_dir / f"adsb_{day}.parquet" if self.cache_dir else None
        meta = cache.with_suffix(".json") if cache else None
        if cache and cache.exists() and meta.exists():
            info = json.loads(meta.read_text(encoding="utf-8"))
            return DaySnapshots(day, True, pd.read_parquet(cache), info["snapshots_read"], info["payload_bytes"], info["warnings"])
        archive = _Archive(self.client, int(float(self.cfg["max_payload_mb"]) * 1_000_000))
        async with self._days:
            try:
                if not await archive.open(day):
                    return DaySnapshots(day, False, payload_bytes=archive.used, warnings=["archive_day_missing"])
                files = await archive.position_files()
                slots = [s for s in sorted(files) if s // 2 in self.cfg["snapshot_hours_utc"]]
                size = int(self.cfg["snapshot_bytes"])
                chunks = await asyncio.gather(*(archive.read(files[s][0], min(size, files[s][1])) for s in slots))
            except (httpx.HTTPError, PayloadCapExceeded, NotAPartialReply, KeyError) as exc:
                problem = f"adsb_read_failed: {describe_error(exc)}"
                logger.warning("%s: %s", day, problem)
                return DaySnapshots(day, False, payload_bytes=archive.used, warnings=[problem])
        tables, warnings = [], []
        for slot, chunk in zip(slots, chunks):
            try:
                tables.append(parse_first_snapshot(chunk))
            except (ValueError, zlib.error) as exc:
                warnings.append(f"snapshot_unreadable: slot {slot}: {describe_error(exc)}")
        if not tables:
            return DaySnapshots(day, False, payload_bytes=archive.used, warnings=warnings + ["no_position_files_found"])
        if len(tables) < 2 * len(self.cfg["snapshot_hours_utc"]):
            warnings.append(f"partial_day: {len(tables)} of {2 * len(self.cfg['snapshot_hours_utc'])} snapshots")
        rows = self._keep(pd.concat(tables, ignore_index=True))
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            rows.to_parquet(cache, index=False)
            meta.write_text(json.dumps({"snapshots_read": len(tables), "payload_bytes": archive.used, "warnings": warnings}), encoding="utf-8")
        return DaySnapshots(day, True, rows, len(tables), archive.used, warnings)

    async def fetch_types(self, wanted: set[str]) -> tuple[dict[int, str], list[str]]:
        """{aircraft address: type code} for the wanted types, from one 9 MB public table."""
        cache = self.cache_dir / "aircraft_types.parquet" if self.cache_dir else None
        if cache and cache.exists():
            table = pd.read_parquet(cache)
        else:
            try:
                reply = await request(self.client, "GET", TYPES_URL)
                table = pd.read_csv(io.BytesIO(gzip.decompress(reply.content)), sep=";", header=None, usecols=[0, 2],
                                    names=["hex", "type"], dtype=str, on_bad_lines="skip").dropna()
            except (httpx.HTTPError, ValueError, OSError) as exc:
                return {}, [f"aircraft_types_failed: {describe_error(exc)}; deliveries cannot be counted"]
            table = table[table.type.str.match(r"B\d|B3XM|P8")]
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                table.to_parquet(cache, index=False)
        return {int(h, 16): t for h, t in zip(table.hex, table.type) if t in wanted}, []

    def sample_days(self, end: date) -> list[date]:
        """Every n-th day from the archive start. An n that 7 does not divide cycles through all weekdays."""
        start, step = date.fromisoformat(str(self.cfg["archive_start"])), int(self.cfg["sample_every_days"])
        return [start + timedelta(days=i) for i in range(0, (end - start).days + 1, step)]
