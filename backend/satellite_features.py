"""
backend/satellite_features.py
==============================
Live satellite vegetation / built-up feature fetcher.

Sources:
  1. Copernicus Data Space – Sentinel-2 L2A via OGC WMS/Process API
     (client_id + client_secret → OAuth2 bearer token)
  2. NASA MODIS MYD13A1 HDF4 tiles (local files, read with pyhdf)
     Tiles: h24v07 and h25v07 covering Pune region

Provides:
  - NDVI  (Normalized Difference Vegetation Index)  → main cooling driver
  - NDBI  (Normalized Difference Built-up Index)    → main heating driver
  - EVI   (Enhanced Vegetation Index, from MODIS)   → supplemental
  - Scene date + data source metadata

BOUNDING BOX:
  SW: 18.385594, 73.731967
  NE: 18.621616, 73.962956
"""

from __future__ import annotations

import os
import struct
import time
from datetime import datetime, timezone
from typing import Optional

import httpx
import numpy as np
from cachetools import TTLCache
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# Sentinel Hub / Copernicus credentials
SH_CLIENT_ID     = os.environ.get("SENTINEL_HUB_CLIENT_ID", "")
SH_CLIENT_SECRET = os.environ.get("SENTINEL_HUB_CLIENT_SECRET", "")
SH_TOKEN_URL     = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
SH_PROCESS_URL   = "https://sh.dataspace.copernicus.eu/api/v1/process"

# NASA Earthdata token
NASA_TOKEN = os.environ.get("NASA_EARTHDATA_TOKEN", "")

# MODIS HDF local files
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODIS_HDF_H24 = os.path.join(_ROOT, "data", "MYD13A1.A2026313.h24v07.061.2026329231023.hdf")
MODIS_HDF_H25 = os.path.join(_ROOT, "data", "MYD13A1.A2026313.h25v07.061.2026329231026.hdf")

# Cache satellite data for 24 hours (Sentinel-2 revisit = 5 days, MODIS = daily)
_sat_cache: TTLCache = TTLCache(maxsize=200, ttl=86400)

# Pune region bounds
PUNE_BBOX = [73.731967, 18.385594, 73.962956, 18.621616]   # [W, S, E, N]

# MODIS sinusoidal tile origin (h25v07 covers Pune's lon range)
# Tile coordinates for MODIS MYD13A1 500m: 2400×2400 pixels per tile
MODIS_TILE_SIZE   = 2400
MODIS_RESOLUTION  = 500   # meters
MODIS_SCALE_NDVI  = 0.0001   # scale factor for 16-bit NDVI values
MODIS_SCALE_EVI   = 0.0001

# Shared OAuth2 token state
_sh_token: dict = {"access_token": None, "expires_at": 0.0}


# ---------------------------------------------------------------------------
# Sentinel Hub helpers
# ---------------------------------------------------------------------------

async def _get_sh_token() -> Optional[str]:
    """Fetch or refresh Sentinel Hub OAuth2 bearer token."""
    now = time.time()
    if _sh_token["access_token"] and now < _sh_token["expires_at"] - 30:
        return _sh_token["access_token"]

    if not SH_CLIENT_ID or not SH_CLIENT_SECRET:
        print("[SAT] Sentinel Hub credentials not set.")
        return None

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
        ) as client:
            resp = await client.post(
                SH_TOKEN_URL,
                data={
                    "grant_type":    "client_credentials",
                    "client_id":     SH_CLIENT_ID,
                    "client_secret": SH_CLIENT_SECRET,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if resp.status_code != 200:
                print(f"[SAT] Statistics API {resp.status_code}: {resp.text[:400]}")
            resp.raise_for_status()
            token_data = resp.json()

        _sh_token["access_token"] = token_data["access_token"]
        _sh_token["expires_at"]   = now + token_data.get("expires_in", 3600)
        print("[SAT] Sentinel Hub token refreshed, valid for",
              token_data.get("expires_in", 3600), "s")
        return _sh_token["access_token"]
    except Exception as exc:
        print(f"[SAT] Token fetch failed: {exc}")
        return None


async def get_sentinel_ndvi_ndbi(lat: float, lon: float,
                                  bbox_deg: float = 0.02) -> dict:
    """
    Fetch NDVI and NDBI for a ~2km bbox around a point using
    Sentinel-2 L2A via Sentinel Hub Process API.

    Returns dict with ndvi, ndbi, scene_date, cloud_cover_pct, source.
    """
    cache_key = ("sh", round(lat, 2), round(lon, 2))
    if cache_key in _sat_cache:
        return {**_sat_cache[cache_key], "from_cache": True}

    token = await _get_sh_token()
    if not token:
        return _sat_fallback("sentinel-hub-token-failed")

    # Bounding box [W, S, E, N]
    bbox = [
        round(lon - bbox_deg, 6), round(lat - bbox_deg, 6),
        round(lon + bbox_deg, 6), round(lat + bbox_deg, 6),
    ]

    result = await _get_sh_statistics(lat, lon, bbox, token)
    if result.get("ndvi") is not None:
        _sat_cache[cache_key] = result
    return {**result, "from_cache": False}


async def _get_sh_statistics(lat: float, lon: float, bbox: list, token: str) -> dict:
    """
    Use Sentinel Hub Statistical API to get mean NDVI/NDBI for a bbox.
    Returns scalar NDVI and NDBI averaged over the bbox pixels.
    """
    STATS_URL = "https://sh.dataspace.copernicus.eu/api/v1/statistics"

    evalscript = """
//VERSION=3
function setup() {
  return {
    input: [{ bands: ["B04", "B08", "B11", "dataMask"], units: "REFLECTANCE" }],
    output: [
      { id: "ndvi", bands: 1 },
      { id: "ndbi", bands: 1 },
      { id: "dataMask", bands: 1 }
    ]
  };
}
function evaluatePixel(samples) {
  let ndvi = (samples.B08 - samples.B04) / (samples.B08 + samples.B04 + 1e-9);
  let ndbi = (samples.B11 - samples.B08) / (samples.B11 + samples.B08 + 1e-9);
  return { ndvi: [ndvi], ndbi: [ndbi], dataMask: [samples.dataMask] };
}
"""

    payload = {
        "input": {
            "bounds": {
                "bbox": bbox,
                "properties": {"crs": "http://www.opengis.net/def/crs/EPSG/0/4326"},
            },
            "data": [{
                "type": "sentinel-2-l2a",
                "dataFilter": {
                    "timeRange": {
                        "from": "2026-10-01T00:00:00Z",
                        "to":   datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                    "maxCloudCoverage": 30,
                },
            }],
        },
        "aggregation": {
            "timeRange": {
                "from": "2026-10-01T00:00:00Z",
                "to":   datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            "aggregationInterval": {"of": "P30D"},
            "evalscript": evalscript,
            "resx": 0.0001,
            "resy": 0.0001,
        },
        "calculations": {
            "ndvi": {"statistics": {"default": {"percentiles": {"k": [25, 50, 75]}}}},
            "ndbi": {"statistics": {"default": {"percentiles": {"k": [25, 50, 75]}}}},
        },
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
        ) as client:
            resp = await client.post(
                STATS_URL,
                json=payload,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type":  "application/json",
                },
            )
            if resp.status_code != 200:
                print(f"[SAT] Statistics API {resp.status_code}: {resp.text[:400]}")
            resp.raise_for_status()
            data = resp.json()

        # Parse the statistical response
        intervals = data.get("data", [])
        if not intervals:
            return _sat_fallback("no-data-in-timerange")

        latest = intervals[-1]
        outputs = latest.get("outputs", {})

        def _extract_mean(output_key: str) -> Optional[float]:
            bands = outputs.get(output_key, {}).get("bands", {})
            b0 = bands.get("B0", {})
            stats = b0.get("stats", {})
            mean = stats.get("mean")
            return round(float(mean), 4) if mean is not None else None

        ndvi = _extract_mean("ndvi")
        ndbi = _extract_mean("ndbi")
        scene_date = latest.get("interval", {}).get("from", "")[:10]

        return {
            "ndvi":           ndvi,
            "ndbi":           ndbi,
            "scene_date":     scene_date,
            "cloud_cover_pct": None,
            "source":         "sentinel-2-l2a-statistics",
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as exc:
        print(f"[SAT] Statistics API failed: {exc}")
        return _sat_fallback("statistics-api-failed")


# ---------------------------------------------------------------------------
# MODIS HDF4 reader
# ---------------------------------------------------------------------------

def _read_modis_hdf4(hdf_path: str, dataset_name: str) -> Optional[np.ndarray]:
    """
    Read a named dataset from a MODIS HDF4 file using pyhdf.
    Returns a numpy array scaled to real values, or None on failure.
    """
    try:
        from pyhdf.SD import SD, SDC
        hdf = SD(hdf_path, SDC.READ)
        datasets = hdf.datasets()

        # Find matching dataset (partial name match)
        matched = [k for k in datasets.keys() if dataset_name.lower() in k.lower()]
        if not matched:
            print(f"[MODIS] Dataset '{dataset_name}' not found. Available: {list(datasets.keys())[:5]}")
            return None

        ds = hdf.select(matched[0])
        data = ds[:]
        attrs = ds.attributes()
        hdf.end()

        # Apply scale factor and fill value
        # MODIS Collection 6/6.1 stores scale_factor=10000.0 (meaning raw / 10000.0)
        scale  = float(attrs.get("scale_factor", 10000.0))
        offset = float(attrs.get("add_offset", 0.0))
        fill   = attrs.get("_FillValue", -3000)
        valid_range = attrs.get("valid_range", [-2000, 10000])

        arr = data.astype(np.float32)
        arr[arr == fill] = np.nan
        arr[(arr < valid_range[0]) | (arr > valid_range[1])] = np.nan
        if scale > 1.0:
            arr = (arr - offset) / scale
        else:
            arr = arr * scale + offset
        return arr

    except ImportError:
        print("[MODIS] pyhdf not installed – install with: pip install pyhdf")
        return None
    except Exception as exc:
        print(f"[MODIS] HDF4 read error ({hdf_path}): {exc}")
        return None


def _modis_pixel_for_latlon(lat: float, lon: float, tile_h: int, tile_v: int) -> tuple[int, int]:
    """
    Convert geographic coordinates (WGS84 lat/lon) to MODIS sinusoidal tile pixel (row, col).
    Uses standard MODIS Sinusoidal projection (sphere radius R = 6371007.181 m).
    """
    import math

    R = 6371007.181
    HALF_CIRCUMFERENCE = math.pi * R
    TILE_WIDTH_M = (2.0 * HALF_CIRCUMFERENCE) / 36.0   # 36 horizontal tiles
    TILE_HEIGHT_M = HALF_CIRCUMFERENCE / 18.0          # 18 vertical tiles
    PIXEL_SIZE_M = TILE_WIDTH_M / MODIS_TILE_SIZE

    lat_rad = math.radians(lat)
    lon_rad = math.radians(lon)

    x_m = R * lon_rad * math.cos(lat_rad)
    y_m = R * lat_rad

    tile_ul_x = -HALF_CIRCUMFERENCE + tile_h * TILE_WIDTH_M
    tile_ul_y = (HALF_CIRCUMFERENCE / 2.0) - tile_v * TILE_HEIGHT_M

    col = int((x_m - tile_ul_x) / PIXEL_SIZE_M)
    row = int((tile_ul_y - y_m) / PIXEL_SIZE_M)

    return row, col


def get_modis_ndvi_for_point(lat: float, lon: float) -> dict:
    """
    Extract NDVI and EVI from local MODIS HDF4 files for a lat/lon point.
    Uses h25v07 (primary Pune tile) with h24v07 as edge fallback.

    Returns dict with ndvi, evi, pixel_quality, scene_date, source.
    """
    cache_key = ("modis", round(lat, 2), round(lon, 2))
    if cache_key in _sat_cache:
        return {**_sat_cache[cache_key], "from_cache": True}

    # Determine which tile covers this point
    # h25v07: lon 60°–70° (covers eastern Pune), h24v07: lon 50°–60° (western fringe)
    # Pune lon range 73.7°–74.0° → both tiles h24 and h25 based on actual tile numbering
    # MYD13A1 tile h25v07: horizontal tile 25, vertical tile 7
    # For India region: h25v07 covers approximately lon 70°-80°, lat 20°-30°

    results = {}
    for hdf_path, h_tile, v_tile in [
        (MODIS_HDF_H25, 25, 7),   # primary Pune tile
        (MODIS_HDF_H24, 24, 7),   # adjacent tile
    ]:
        if not os.path.exists(hdf_path):
            continue

        ndvi_arr = _read_modis_hdf4(hdf_path, "500m 16 days NDVI")
        evi_arr  = _read_modis_hdf4(hdf_path, "500m 16 days EVI")

        if ndvi_arr is None:
            continue

        row, col = _modis_pixel_for_latlon(lat, lon, h_tile, v_tile)

        if 0 <= row < ndvi_arr.shape[0] and 0 <= col < ndvi_arr.shape[1]:
            ndvi_val = ndvi_arr[row, col]
            evi_val  = evi_arr[row, col] if evi_arr is not None else None

            if not np.isnan(ndvi_val):
                results = {
                    "ndvi":        round(float(ndvi_val), 4),
                    "evi":         round(float(evi_val), 4) if evi_val is not None and not np.isnan(evi_val) else None,
                    "pixel_row":   row,
                    "pixel_col":   col,
                    "tile":        f"h{h_tile:02d}v{v_tile:02d}",
                    "scene_date":  "2026-11-09",   # day 313 of 2026 = Nov 9
                    "resolution_m": 500,
                    "source":      "modis-myd13a1-local-hdf4",
                    "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
                    "from_cache":  False,
                }
                _sat_cache[cache_key] = results
                return results

    # Fallback if no valid pixel found
    return _modis_fallback()


def get_modis_ward_stats() -> dict:
    """
    Compute mean NDVI/EVI for all pixels covering the Pune bounding box
    from both MODIS tiles. Used for ward-level dashboard.
    """
    cache_key = "modis_pune_stats"
    if cache_key in _sat_cache:
        return _sat_cache[cache_key]

    all_ndvi = []
    all_evi  = []

    for hdf_path, h_tile, v_tile in [
        (MODIS_HDF_H25, 25, 7),
        (MODIS_HDF_H24, 24, 7),
    ]:
        if not os.path.exists(hdf_path):
            continue

        ndvi_arr = _read_modis_hdf4(hdf_path, "500m 16 days NDVI")
        evi_arr  = _read_modis_hdf4(hdf_path, "500m 16 days EVI")
        if ndvi_arr is None:
            continue

        # Get pixel range for Pune bbox
        row_sw, col_sw = _modis_pixel_for_latlon(PUNE_BBOX[1], PUNE_BBOX[0], h_tile, v_tile)
        row_ne, col_ne = _modis_pixel_for_latlon(PUNE_BBOX[3], PUNE_BBOX[2], h_tile, v_tile)

        r_min, r_max = min(row_sw, row_ne), max(row_sw, row_ne)
        c_min, c_max = min(col_sw, col_ne), max(col_sw, col_ne)

        # Clamp to array bounds
        r_min = max(0, r_min); r_max = min(ndvi_arr.shape[0] - 1, r_max)
        c_min = max(0, c_min); c_max = min(ndvi_arr.shape[1] - 1, c_max)

        if r_min < r_max and c_min < c_max:
            patch_ndvi = ndvi_arr[r_min:r_max, c_min:c_max].flatten()
            valid_ndvi = patch_ndvi[~np.isnan(patch_ndvi)]
            all_ndvi.extend(valid_ndvi.tolist())

            if evi_arr is not None:
                patch_evi = evi_arr[r_min:r_max, c_min:c_max].flatten()
                valid_evi = patch_evi[~np.isnan(patch_evi)]
                all_evi.extend(valid_evi.tolist())

    if not all_ndvi:
        return _modis_fallback()

    result = {
        "mean_ndvi":    round(float(np.mean(all_ndvi)), 4),
        "max_ndvi":     round(float(np.max(all_ndvi)), 4),
        "min_ndvi":     round(float(np.min(all_ndvi)), 4),
        "mean_evi":     round(float(np.mean(all_evi)), 4) if all_evi else None,
        "pixel_count":  len(all_ndvi),
        "scene_date":   "2026-11-09",
        "resolution_m": 500,
        "source":       "modis-myd13a1-local-hdf4",
        "tiles_used":   ["h24v07", "h25v07"],
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    _sat_cache[cache_key] = result
    return result


# ---------------------------------------------------------------------------
# Public unified getter
# ---------------------------------------------------------------------------

async def get_best_ndvi_ndbi(lat: float, lon: float) -> dict:
    """
    Returns the best available NDVI/NDBI for a point.
    Priority: Sentinel-2 (most recent, 10m) → MODIS local HDF4 (500m, guaranteed).
    """
    # Try Sentinel-2 first (higher resolution, cloud-aware)
    sh_result = await get_sentinel_ndvi_ndbi(lat, lon)
    if sh_result.get("ndvi") is not None and sh_result.get("source") != "fallback":
        return {**sh_result, "primary_source": "sentinel-2"}

    # Fall back to local MODIS HDF4
    modis_result = get_modis_ndvi_for_point(lat, lon)
    return {**modis_result, "primary_source": "modis-local", "ndbi": None}


# ---------------------------------------------------------------------------
# Fallbacks
# ---------------------------------------------------------------------------

def _sat_fallback(reason: str = "unknown") -> dict:
    return {
        "ndvi": None, "ndbi": None,
        "scene_date": None, "cloud_cover_pct": None,
        "source": "fallback", "reason": reason,
        "from_cache": False,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }

def _modis_fallback() -> dict:
    return {
        "ndvi": None, "evi": None,
        "scene_date": None, "resolution_m": 500,
        "source": "modis-fallback",
        "from_cache": False,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
