"""
backend/air_quality.py
======================
Real-time air quality fetcher using OpenAQ v3 API.

Collects for Pune's bounding box:
  - PM2.5  (Fine particulate matter, µg/m³)
  - PM10   (Coarse particulate matter, µg/m³)
  - NO₂    (Nitrogen dioxide, µg/m³)
  - SO₂    (Sulfur dioxide, µg/m³)
  - CO     (Carbon monoxide, µg/m³)
  - O₃     (Ozone, µg/m³)

BOUNDING BOX (Pune PMC):
  SW: 18.385594, 73.731967
  NE: 18.621616, 73.962956
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Optional

import httpx
from cachetools import TTLCache
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
OPENAQ_API_KEY  = os.environ.get("OPENAQ_API_KEY", "")
OPENAQ_BASE_URL = "https://api.openaq.org/v3"

# Cache air quality for 30 minutes (stations update hourly)
_aq_cache: TTLCache = TTLCache(maxsize=100, ttl=1800)

# Pune search radius (km → metres for API)
PUNE_CENTER_LAT  = 18.5204
PUNE_CENTER_LON  = 73.8567
PUNE_RADIUS_M    = 25_000   # 25 km (OpenAQ v3 max radius) covers Pune PMC

# AQI category thresholds for PM2.5 (µg/m³, India NAAQ standards)
AQI_THRESHOLDS = [
    (0,   30,  "Good",          "#00e400"),
    (30,  60,  "Satisfactory",  "#ffff00"),
    (60,  90,  "Moderately Polluted", "#ff7e00"),
    (90,  120, "Poor",          "#ff0000"),
    (120, 250, "Very Poor",     "#8f3f97"),
    (250, 9999,"Severe",        "#7e0023"),
]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def _fetch_station_latest(client: httpx.AsyncClient, loc: dict, headers: dict) -> dict:
    """Fetch /locations/{id}/latest and map sensorsId -> parameter name/units."""
    loc_id = loc.get("id")
    sensor_meta = {}
    for s in loc.get("sensors", []):
        sid = s.get("id")
        param = s.get("parameter", {})
        if sid is not None:
            sensor_meta[sid] = (
                param.get("name", "").lower(),
                param.get("units", "µg/m³"),
            )

    readings = {}
    latest_dt = None
    try:
        r = await client.get(f"{OPENAQ_BASE_URL}/locations/{loc_id}/latest", headers=headers)
        r.raise_for_status()
        for item in r.json().get("results", []):
            sid = item.get("sensorsId")
            val = item.get("value")
            if sid in sensor_meta and val is not None:
                p_name, unit = sensor_meta[sid]
                readings[p_name] = {"value": round(float(val), 2), "unit": unit}
                dt_utc = item.get("datetime", {}).get("utc")
                if dt_utc and (latest_dt is None or dt_utc > latest_dt):
                    latest_dt = dt_utc
    except Exception as exc:
        print(f"[AQ] Latest fetch failed for station {loc_id}: {exc}")

    return {
        "station_id":   loc_id,
        "station_name": loc.get("name", "Unknown"),
        "latitude":     loc.get("coordinates", {}).get("latitude"),
        "longitude":    loc.get("coordinates", {}).get("longitude"),
        "distance_m":   loc.get("distance"),
        "last_updated": latest_dt,
        "readings":     readings,
    }


async def get_pune_air_quality() -> dict:
    """
    Fetch latest air quality readings for all OpenAQ stations in Pune.
    Returns aggregated stats + per-station breakdown.
    """
    cache_key = "pune_aq_city"
    if cache_key in _aq_cache:
        return {**_aq_cache[cache_key], "from_cache": True}

    headers = {"X-API-Key": OPENAQ_API_KEY} if OPENAQ_API_KEY else {}

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
        ) as client:
            # Step 1: Find stations near Pune
            loc_resp = await client.get(
                f"{OPENAQ_BASE_URL}/locations",
                params={
                    "coordinates": f"{PUNE_CENTER_LAT},{PUNE_CENTER_LON}",
                    "radius":      PUNE_RADIUS_M,
                    "limit":       40,
                },
                headers=headers,
            )
            loc_resp.raise_for_status()
            locations = loc_resp.json().get("results", [])

            if not locations:
                return _aq_fallback("no-stations-found")

            # Sort by most recently active station first
            locations.sort(
                key=lambda x: (x.get("datetimeLast") or {}).get("utc") or "",
                reverse=True,
            )

            # Step 2: Fetch /latest concurrently for top 8 active stations
            station_results = await asyncio.gather(*[
                _fetch_station_latest(client, loc, headers)
                for loc in locations[:8]
            ])

        station_data = [s for s in station_results if s["readings"]]
        pm25_readings = [s["readings"]["pm25"]["value"] for s in station_data if "pm25" in s["readings"]]
        pm10_readings = [s["readings"]["pm10"]["value"] for s in station_data if "pm10" in s["readings"]]
        no2_readings  = [s["readings"]["no2"]["value"]  for s in station_data if "no2"  in s["readings"]]

        # Compute city-wide averages
        def _safe_mean(vals: list) -> Optional[float]:
            return round(sum(vals) / len(vals), 2) if vals else None

        mean_pm25 = _safe_mean(pm25_readings)
        mean_pm10 = _safe_mean(pm10_readings)
        mean_no2  = _safe_mean(no2_readings)

        aqi_label, aqi_color = _pm25_to_aqi_category(mean_pm25)

        result = {
            "city":              "Pune",
            "station_count":     len(station_data),
            "mean_pm25_ugm3":    mean_pm25,
            "mean_pm10_ugm3":    mean_pm10,
            "mean_no2_ugm3":     mean_no2,
            "aqi_category":      aqi_label,
            "aqi_color":         aqi_color,
            "stations":          station_data,
            "fetched_at_utc":    datetime.now(timezone.utc).isoformat(),
            "source":            "openaq-v3",
            "from_cache":        False,
        }
        _aq_cache[cache_key] = result
        return result

    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        print(f"[AQ] OpenAQ API error {status}: {exc.response.text[:200]}")
        if status == 401:
            return _aq_fallback("invalid-api-key")
        return _aq_fallback(f"http-{status}")
    except Exception as exc:
        print(f"[AQ] Air quality fetch failed: {exc}")
        return _aq_fallback("request-failed")


async def get_air_quality_for_location(lat: float, lon: float,
                                        radius_m: int = 5000) -> dict:
    """
    Fetch air quality for a specific point (ward centroid or pixel).
    Finds the nearest OpenAQ station within radius_m metres.
    """
    cache_key = (round(lat, 2), round(lon, 2))
    if cache_key in _aq_cache:
        return {**_aq_cache[cache_key], "from_cache": True}

    headers = {"X-API-Key": OPENAQ_API_KEY} if OPENAQ_API_KEY else {}

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=5.0),
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
        ) as client:
            resp = await client.get(
                f"{OPENAQ_BASE_URL}/locations",
                params={
                    "coordinates": f"{lat},{lon}",
                    "radius":      min(radius_m, 25000),
                    "limit":       5,
                },
                headers=headers,
            )
            resp.raise_for_status()
            locations = resp.json().get("results", [])

            if not locations:
                if radius_m < 25000:
                    return await get_air_quality_for_location(lat, lon, 25000)
                return _aq_fallback("no-nearby-station")

            locations.sort(
                key=lambda x: (x.get("datetimeLast") or {}).get("utc") or "",
                reverse=True,
            )
            station = await _fetch_station_latest(client, locations[0], headers)

        readings = station["readings"]
        pm25  = readings.get("pm25", {}).get("value")
        aqi_label, aqi_color = _pm25_to_aqi_category(pm25)

        result = {
            "station_id":        station["station_id"],
            "station_name":      station["station_name"],
            "distance_m":        station["distance_m"],
            "last_updated":      station["last_updated"],
            "readings":          readings,
            "pm25_ugm3":         pm25,
            "pm10_ugm3":         readings.get("pm10", {}).get("value"),
            "no2_ugm3":          readings.get("no2", {}).get("value"),
            "aqi_category":      aqi_label,
            "aqi_color":         aqi_color,
            "fetched_at_utc":    datetime.now(timezone.utc).isoformat(),
            "source":            "openaq-v3",
            "from_cache":        False,
        }
        _aq_cache[cache_key] = result
        return result

    except Exception as exc:
        print(f"[AQ] Location AQ fetch failed: {exc}")
        return _aq_fallback("request-failed")


def invalidate_cache():
    """Clear all air quality caches."""
    _aq_cache.clear()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pm25_to_aqi_category(pm25: Optional[float]) -> tuple[str, str]:
    """Map PM2.5 µg/m³ to India NAAQ AQI category and colour."""
    if pm25 is None:
        return "Unknown", "#aaaaaa"
    for lo, hi, label, color in AQI_THRESHOLDS:
        if lo <= pm25 < hi:
            return label, color
    return "Severe", "#7e0023"


def _aq_fallback(reason: str = "unknown") -> dict:
    return {
        "city":           "Pune",
        "station_count":  0,
        "mean_pm25_ugm3": None,
        "mean_pm10_ugm3": None,
        "mean_no2_ugm3":  None,
        "aqi_category":   "Unknown",
        "aqi_color":      "#aaaaaa",
        "stations":       [],
        "source":         "openaq-fallback",
        "reason":         reason,
        "from_cache":     False,
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
    }
