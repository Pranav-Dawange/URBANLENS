# Live Air Temperature vs. Model-Predicted Land Surface Temperature

## What This Feature Is

The `GET /wards/live-temperature` endpoint returns two temperature values
per ward side by side:

| Field | Source | Type |
|---|---|---|
| `live_air_temperature_c` | Open-Meteo free weather API | **Live, real-time** |
| `mean_predicted_lst_c` | UrbanLensAI Random Forest model | **Static, model prediction** |

These are **two fundamentally different physical quantities**. They must be
displayed as separate, clearly labelled values — never merged, averaged, or
compared as if they measure the same thing.

---

## live_air_temperature_c

- **What it is**: Standard ambient air temperature at 2 metres above ground,
  in degrees Celsius.
- **Source**: [Open-Meteo](https://open-meteo.com/) free public weather API.
  No API key required. Queried at the geographic centroid of each ward
  polygon (from the PMC GeoJSON).
- **How it is fetched**: `GET /v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m`
- **Provenance**: This is a real-time reading from a public third-party weather
  service. **It is NOT an output of our trained machine learning model.**
- **Caching**: Results are cached in-process for 10 minutes per ward
  (`LIVE_TEMP_CACHE_TTL_SECONDS = 600`). Weather does not meaningfully change
  faster than this cadence.
- **Error handling**: If the Open-Meteo API is unreachable (network timeout,
  service outage, etc.), `live_air_temperature_c` will be `null` for that ward.
  The endpoint does not fail — it returns the model data and reports `null`
  for the live temperature. The server logs a `[WARN]` message.

---

## mean_predicted_lst_c

- **What it is**: Mean Land Surface Temperature (LST) across all 30 m pixel
  locations within the ward, in degrees Celsius.
- **Source**: UrbanLensAI Random Forest model (`urbanlens_rf_deploy_model.pkl`),
  trained on Landsat-8 thermal imagery and derived indices (NDVI, NDBI, NDWI,
  elevation, slope, population density).
- **Provenance**: Aggregated by `database/build_ward_summary.py` using a
  spatial join of all 555,939 model-predicted pixels to PMC ward polygons.
  This is a **static, pre-computed prediction** — it is NOT a live measurement.
- **When it was computed**: See `model_computed_at` in each ward's response.

---

## Why These Values Differ

LST and air temperature are measured at different physical layers and with
different instruments:

| Property | Air Temperature (2m) | Land Surface Temperature |
|---|---|---|
| Measurement layer | Ambient air in shade | Top of the ground surface |
| Sensor type | Weather station | Thermal infrared satellite |
| Typical daytime range (Pune, summer) | 28–36 °C | 38–55 °C |
| Typical excess of LST over air temp | 5–15 °C (built-up areas) | — |

Over concrete, asphalt, and rooftops — the surfaces that dominate dense urban
wards — the **surface absorbs solar radiation and re-radiates it as heat**,
driving LST well above ambient air temperature. This phenomenon is the core
Urban Heat Island (UHI) effect that UrbanLensAI is designed to map and explain.

At midday in summer, a ward with a `mean_predicted_lst_c` of 42 °C may have a
`live_air_temperature_c` of 32 °C. **Both readings are correct — they measure
different things.**

---

## API Contract

The endpoint guarantees:
- Both fields are always present in the response schema.
- `live_air_temperature_c` may be `null` if the weather API was unreachable.
- `mean_predicted_lst_c` is always a float if the ward summary has been built.
- `live_temp_from_cache = true` means no new Open-Meteo call was made for
  that ward (served from the 10-minute in-process cache).
- `live_temp_source` and `lst_source` strings in each ward entry provide
  machine-readable provenance for frontend display.

---

## Implementation Notes

- `get_live_temperature(lat, lon)` — `database/db_utils.py`, Function 8.
  Calls Open-Meteo with `httpx.get(..., timeout=5.0)`. Never raises.
- `get_live_temperature_cached(ward_id, lat, lon)` — `database/db_utils.py`, Function 9.
  In-memory dict-based TTL cache, 10-minute expiry per ward.
- `get_all_wards_with_live_temp()` — `database/db_utils.py`, Function 10.
  Combines Supabase ward data + live temperatures into the combined response.
- Ward centroids come from the geometric centroid of each ward polygon in
  `data/pune-admin-wards.geojson`, computed via Shapely at first call and
  cached in `_WARD_CENTROIDS`. No database schema change was required.
- The `/wards/live-temperature` route is registered **before** `/wards/{ward_id}`
  in `backend/main.py` to ensure correct FastAPI route resolution.
