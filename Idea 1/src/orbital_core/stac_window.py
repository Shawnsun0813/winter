"""CRS-safe windowed reads of cloud-optimised GeoTIFFs. Never downloads a full scene."""
from __future__ import annotations

import logging
import re
import warnings as py_warnings
from dataclasses import dataclass, field

import numpy as np
import rasterio
from rasterio.errors import NotGeoreferencedWarning, RasterioError
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
from rasterio.windows import Window, from_bounds
from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry

from orbital_core.env import configure_gdal_env

logger = logging.getLogger(__name__)
# rasterio builds each mask in a scratch raster and, when threaded, warns that the scratch raster
# has no geotransform. The masks themselves are identical with and without threads.
py_warnings.filterwarnings("ignore", category=NotGeoreferencedWarning, module="rasterio.features")
MAX_WINDOW_BYTES = 250_000  # decoded pixels per pass, summed over the bands read


@dataclass
class WindowRead:
    """Pixels plus one boolean mask per requested geometry (True = inside)."""

    data: np.ndarray | None
    masks: dict[str, np.ndarray] = field(default_factory=dict)
    decoded_bytes: int = 0
    nodata_ratio: float = 1.0
    is_valid: bool = False
    warnings: list[str] = field(default_factory=list)


def to_vsicurl(href: str) -> str:
    return f"/vsicurl/{href}" if href.startswith(("http://", "https://")) else href


def read_cog_window(
    href: str,
    extent_wgs84: BaseGeometry,
    geometries_wgs84: dict[str, BaseGeometry] | None = None,
    max_bytes: int = MAX_WINDOW_BYTES,
) -> WindowRead:
    """Read the pixels covering extent_wgs84, reprojecting the geometry to the raster CRS first."""
    configure_gdal_env()
    try:
        with rasterio.open(to_vsicurl(href)) as src:
            if src.crs is None:
                raise ValueError("raster has no CRS")
            extent = shape(transform_geom("EPSG:4326", src.crs, mapping(extent_wgs84)))
            raw = from_bounds(*extent.bounds, transform=src.transform)
            col, row = int(np.floor(raw.col_off)), int(np.floor(raw.row_off))
            window = Window(
                col,
                row,
                int(np.ceil(raw.col_off + raw.width)) - col,
                int(np.ceil(raw.row_off + raw.height)) - row,
            )
            size = int(window.width * window.height * np.dtype(src.dtypes[0]).itemsize)
            if size > max_bytes:
                raise ValueError(f"window needs {size} bytes, cap is {max_bytes}")
            fill = src.nodata if src.nodata is not None else 0
            data = src.read(1, window=window, boundless=True, fill_value=fill)
            grid = src.window_transform(window)
            masks = {
                name: geometry_mask(
                    [transform_geom("EPSG:4326", src.crs, mapping(geom))],
                    out_shape=data.shape,
                    transform=grid,
                    invert=True,
                )
                for name, geom in (geometries_wgs84 or {}).items()
            }
            nodata_ratio = float(np.mean(data == fill))
    except (RasterioError, ValueError, OSError) as exc:
        # Signed links carry an access token after the "?", which must never reach a log.
        problem = re.sub(r"\?[^\s'\"]+", "", str(exc))
        logger.warning("window read failed for %s: %s", href.split("?")[0], problem)
        return WindowRead(data=None, warnings=[f"window_read_failed: {problem}"])
    warnings = ["window_is_all_nodata"] if nodata_ratio >= 1.0 else []
    return WindowRead(data, masks, size, nodata_ratio, not warnings, warnings)
