"""Shared polite HTTP: a cap on parallel requests per host, and retries when throttled."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class PoliteClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        per_host: int = 2,
        attempts: int = 4,
        backoff_s: float = 1.0,
    ) -> None:
        self._client = client
        self._attempts = attempts
        self._backoff_s = backoff_s
        self._gates: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(per_host))

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        async with self._gates[urlsplit(url).netloc]:
            for attempt in range(1, self._attempts + 1):
                try:
                    response = await self._client.request(method, url, **kwargs)
                    if response.status_code not in RETRY_STATUS:
                        response.raise_for_status()
                        return response
                    problem = f"HTTP {response.status_code}"
                except httpx.TransportError as exc:
                    problem = repr(exc)
                if attempt < self._attempts:
                    await asyncio.sleep(self._backoff_s * 2 ** (attempt - 1))
            raise RuntimeError(f"{url} failed after {self._attempts} attempts: {problem}")

    async def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, params=params, **kwargs)
