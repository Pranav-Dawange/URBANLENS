"""
backend/rt_features.py
======================
Real-time atmospheric feature fetcher using Open-Meteo API (free, no key required).

Provides live weather data for a lat/lon point:
  - Temperature (2m air), Humidity, Wind speed, Precipitation
  - Shortwave radiation (solar input – key LST driver)
  - Precipitation probability

Used by /predict/realtime and /hotspots/realtime endpoints to blend
live atmospheric conditions with static RF model predictions.

BOUNDING BOX (Pune PMC region):
  SW: 18.385594, 73.731967
  NE: 18.621616, 73.962956
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone
from typing import Optional

import httpx
from cachetools import TTLCache

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
OPEN_METEO_BASE = "https://api.open-meteo.com/v1/forecast"

# Cache per-location for 10 minutes (Open-Meteo updates hourly)
_atm_cache: TTLCache = TTLCache(maxsize=500, ttl=600)

# Pune region bbox
PUNE_SW = (18.385594, 73.731967)
PUNE_NE = (18.621616, 73.962956)
PUNE_CENTER = (18.5204, 73.8567)

# Cloud-cover → LST reduction empirical scale (°C per 100% cloud cover)
CLOUD_LST_SCALE = -2.8
# Solar radiation baseline for Pune (W/m²) – annual mean clear-sky
RADIATION_BASELINE = 320.0
# Radiation sensitivity (°C per 100 W/m² above/below baseline)
RADIATION_LST_SCALE = 0.9


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def get_live_atmospheric_data(lat: float, lon: float) -> dict:
    """
    Fetch real-time atmospheric conditions from Open-Meteo for a point.
    Returns a dict with current weather vars + a computed lst_adjustment_c.

    Parameters
    ----------
    lat, lon : coordinates of the target pixel / ward centroid

    Returns
    -------
    dict with keys:
        live_air_temp_c         – 2m air temperature (°C)
        live_humidity_pct       – relative humidity (%)
        live_wind_speed_kmh     – wind speed at 10m (km/h)
        live_precipitation_mm   – current precipitation (mm)
        live_radiation_wm2      – shortwave solar radiation (W/m²)
        live_precip_prob_pct    – precipitation probability (%)
        lst_adjustment_c        – computed LST delta to add to RF prediction
        from_cache              – True if result came from local cache
        fetched_at_utc          – ISO timestamp
        source                  – "open-meteo"
    """
    cache_key = (round(lat, 3), round(lon, 3))
    if cache_key in _atm_cache:
        cached = dict(_atm_cache[cache_key])
        cached["from_cache"] = True
        return cached

    params = {
        "latitude":   lat,
        "longitude":  lon,
        "current":    "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,shortwave_radiation",
        "hourly":     "temperature_2m,relative_humidity_2m,shortwave_radiation,precipitation_probability,wind_speed_10m",
        "timezone":   "Asia/Kolkata",
        "forecast_days": 1,
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=5.0),
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
        ) as client:
            resp = await client.get(OPEN_METEO_BASE, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        print(f"[RT_FEATURES] Open-Meteo fetch failed for ({lat},{lon}): {exc}")
        return _fallback_response(lat, lon)

    current = data.get("current", {})

    air_temp    = current.get("temperature_2m")
    humidity    = current.get("relative_humidity_2m")
    wind        = current.get("wind_speed_10m")
    precip      = current.get("precipitation", 0.0)
    radiation   = current.get("shortwave_radiation", RADIATION_BASELINE)

    # Pull precipitation probability from first hourly slot
    hourly          = data.get("hourly", {})
    precip_prob_arr = hourly.get("precipitation_probability", [None])
    precip_prob     = precip_prob_arr[0] if precip_prob_arr else None

    # -----------------------------------------------------------------------
    # Compute LST adjustment from live atmospheric state
    # Cloud cover proxy: derive from radiation vs clear-sky baseline
    # Heavy rain/cloud → lower LST; high radiation → higher LST
    # -----------------------------------------------------------------------
    radiation_safe = radiation if radiation is not None else RADIATION_BASELINE
    radiation_delta = (radiation_safe - RADIATION_BASELINE) / 100.0
    lst_adj = round(radiation_delta * RADIATION_LST_SCALE, 3)

    # Precipitation damping (rain cools surface ~0.5–1.5°C)
    precip_safe = precip if precip is not None else 0.0
    if precip_safe > 0.5:
        lst_adj -= min(1.5, precip_safe * 0.3)

    result = {
        "live_air_temp_c":       round(air_temp, 2) if air_temp is not None else None,
        "live_humidity_pct":     round(humidity, 1) if humidity is not None else None,
        "live_wind_speed_kmh":   round(wind, 1) if wind is not None else None,
        "live_precipitation_mm": round(precip_safe, 2),
        "live_radiation_wm2":    round(radiation_safe, 1),
        "live_precip_prob_pct":  precip_prob,
        "lst_adjustment_c":      round(lst_adj, 3),
        "from_cache":            False,
        "fetched_at_utc":        datetime.now(timezone.utc).isoformat(),
        "source":                "open-meteo",
    }

    _atm_cache[cache_key] = result
    return result


async def get_pune_city_weather() -> dict:
    """
    Convenience wrapper – fetches weather for Pune city center.
    Used by the ward-level dashboard endpoint.
    """
    return await get_live_atmospheric_data(PUNE_CENTER[0], PUNE_CENTER[1])


async def get_ward_atmospheric_batch(ward_centroids: list[dict]) -> list[dict]:
    """
    Concurrently fetch atmospheric data for all ward centroids.

    Parameters
    ----------
    ward_centroids : list of dicts with keys 'ward_id', 'latitude', 'longitude'

    Returns
    -------
    list of dicts: each ward centroid dict merged with atmospheric data
    """
    tasks = [
        get_live_atmospheric_data(w["latitude"], w["longitude"])
        for w in ward_centroids
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    merged = []
    for ward, atm in zip(ward_centroids, results):
        if isinstance(atm, Exception):
            atm = _fallback_response(ward["latitude"], ward["longitude"])
        merged.append({**ward, "atmosphere": atm})
    return merged


def invalidate_cache(lat: float = None, lon: float = None):
    """Clear cache for a specific point or the entire cache."""
    if lat is not None and lon is not None:
        key = (round(lat, 3), round(lon, 3))
        _atm_cache.pop(key, None)
    else:
        _atm_cache.clear()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _fallback_response(lat: float, lon: float) -> dict:
    """Return a neutral fallback when the API is unreachable."""
    return {
        "live_air_temp_c":       None,
        "live_humidity_pct":     None,
        "live_wind_speed_kmh":   None,
        "live_precipitation_mm": None,
        "live_radiation_wm2":    None,
        "live_precip_prob_pct":  None,
        "lst_adjustment_c":      0.0,   # zero adjustment → static prediction unchanged
        "from_cache":            False,
        "fetched_at_utc":        datetime.now(timezone.utc).isoformat(),
        "source":                "open-meteo-fallback",
        "error":                 "API unavailable – using zero adjustment",
    }
