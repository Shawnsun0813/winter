"""GDAL environment for cheap HTTP Range reads through /vsicurl/."""
from __future__ import annotations

import os

GDAL_HTTP_ENV: dict[str, str] = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.tiff",
    "GDAL_HTTP_MAX_RETRY": "4",
    "GDAL_HTTP_RETRY_DELAY": "1",
    "GDAL_HTTP_TIMEOUT": "40",
    "GDAL_HTTP_CONNECTTIMEOUT": "15",
}


def configure_gdal_env() -> dict[str, str]:
    """Set the GDAL HTTP options (without overriding values the user already set)."""
    for key, value in GDAL_HTTP_ENV.items():
        os.environ.setdefault(key, value)
    return {key: os.environ[key] for key in GDAL_HTTP_ENV}
