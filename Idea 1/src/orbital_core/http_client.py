"""One shared async GET/POST with retries, so each adapter stays small."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

USER_AGENT = "orbital-lab/2.0"
logging.getLogger("httpx").setLevel(logging.WARNING)  # at INFO it prints every URL, and some hold an API key
RETRY_STATUS = {429, 500, 502, 503, 504}


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=90.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}, transport=transport
    )


async def request(
    client: httpx.AsyncClient, method: str, url: str, *, attempts: int = 4, backoff_s: float = 2.0, **kw: Any
) -> httpx.Response:
    """Raises httpx.HTTPError when the source still fails after the last attempt."""
    for attempt in range(1, attempts + 1):
        try:
            response = await client.request(method, url, **kw)
            if response.status_code not in RETRY_STATUS or attempt == attempts:
                response.raise_for_status()
                return response
        except httpx.TransportError:
            if attempt == attempts:
                raise
        await asyncio.sleep(backoff_s * attempt)
    raise AssertionError("unreachable")


def describe_error(exc: Exception) -> str:
    """Error text that is safe to log: never includes the URL, which may hold an API key."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__ if isinstance(exc, httpx.HTTPError) else f"{type(exc).__name__}: {exc}"
