"""Shared async HTTP: retry with backoff, ArcGIS error unwrapping, small JSON disk cache."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = "dataselection-research/2.0"
RETRY_STATUS = {429, 500, 502, 503, 504}


class SourceError(RuntimeError):
    """A data source answered with an error, or never answered."""


def new_client(timeout_s: float = 60.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout_s, follow_redirects=True, headers={"User-Agent": USER_AGENT},
        limits=httpx.Limits(max_connections=16),
    )


async def request(
    client: httpx.AsyncClient, method: str, url: str, *, attempts: int = 4, backoff_s: float = 1.0, **kw: Any
) -> httpx.Response:
    last = ""
    for i in range(attempts):
        try:
            r = await client.request(method, url, **kw)
            if r.status_code not in RETRY_STATUS:
                if r.is_error:
                    raise SourceError(f"{method} {url} -> HTTP {r.status_code}")
                return r
            last = f"HTTP {r.status_code}"
        except httpx.TransportError as e:
            last = repr(e)
        logger.warning("retry %d/%d %s: %s", i + 1, attempts, url, last)
        await asyncio.sleep(backoff_s * 2**i)
    raise SourceError(f"{method} {url} failed after {attempts} attempts: {last}")


async def request_json(client: httpx.AsyncClient, method: str, url: str, **kw: Any) -> Any:
    data = (await request(client, method, url, **kw)).json()
    if isinstance(data, dict) and data.get("error"):
        raise SourceError(f"{url}: {data['error']}")
    return data


class JsonCache:
    """Keeps slow, rate-limited or AUP-bound responses on disk."""

    def __init__(self, directory: Path | None, ttl_hours: float = 24.0 * 7):
        self.directory, self.ttl_s = directory, ttl_hours * 3600.0

    async def get(self, key: str, fetch: Callable[[], Awaitable[Any]]) -> Any:
        if self.directory is None:
            return await fetch()
        path = self.directory / (re.sub(r"[^A-Za-z0-9_.-]+", "_", key) + ".json")
        if path.exists() and time.time() - path.stat().st_mtime < self.ttl_s:
            return json.loads(path.read_text(encoding="utf-8"))
        value = await fetch()
        self.directory.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return value
