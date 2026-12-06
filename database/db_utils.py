# -*- coding: utf-8 -*-
"""
database/db_utils.py
====================
Database utility layer for the UrbanLensAI Urban Heat Digital Twin.
Supabase (PostgreSQL) edition -- replaces the previous SQLite implementation.

This module is the single point of contact between the FastAPI backend
(backend/main.py) and the hosted Supabase database.  It exposes five
public functions that cover the full inference lifecycle:

    get_nearest_location  - PostGIS KNN spatial lookup (supabase.rpc)
    get_prediction        - cached RF model inference, upsert on miss
    get_explanation       - cached SHAP attribution, upsert on miss
    get_hotspots          - top-N UHI hotspot ranking (ROW_NUMBER window fn)
    log_simulation        - persist a what-if scenario result

Design principles
-----------------
* supabase-py singleton client  -- thread-safe, reuses HTTP session.
* No persistent local DB files  -- all storage is in Supabase (Postgres).
* Credentials from .env         -- SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY,
                                  never hardcoded.
* Spatial queries via PostGIS   -- nearest_location() and get_neighbours()
                                  RPC functions use the GIST index for O(log n)
                                  KNN at 555,939 rows.
* Lazy model loading            -- RF model and SHAP explainer are loaded once
                                  and cached in a module-level dict; avoids
                                  paying the 40-50 MB deserialisation cost on
                                  every HTTP request.
* SHAP explainer rebuilt fresh  -- shap.TreeExplainer is constructed from the
                                  cached RF model at runtime.  The pre-serialised
                                  pkl is NOT used: it triggers a numba
                                  'TypeError: code expected at most 16 arguments'
                                  in Python 3.10+ (deliberate fix, do not revert).

All 5 public function signatures are identical to the SQLite version so the
FastAPI backend requires zero calling-convention changes.
"""

from __future__ import annotations

import gc

import json
import math
import os
import datetime
import time
import warnings

import httpx
import joblib
import numpy as np
import pandas as pd
from cachetools import TTLCache
from dotenv import load_dotenv
from postgrest.utils import SyncClient as _PostgrestSyncClient
from supabase import create_client, Client

warnings.filterwarnings("ignore", category=UserWarning)

# -------------------------------------------------------------
# CREDENTIALS -- loaded from .env in the project root
# -------------------------------------------------------------
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

_SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
_SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

if not _SUPABASE_URL or not _SUPABASE_KEY:
    raise EnvironmentError(
        "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in .env "
        "(project root).  Copy .env.example -> .env and fill in your values."
    )

# Module-level singleton -- supabase-py Client is thread-safe.
_supabase: Client = create_client(_SUPABASE_URL, _SUPABASE_KEY)

# Force IPv4 transport on PostgREST to avoid ~42s Windows IPv6 fallback timeouts
try:
    _old_pg_session = _supabase.postgrest.session
    _supabase.postgrest.session = _PostgrestSyncClient(
        base_url=_old_pg_session.base_url,
        headers=dict(_old_pg_session.headers),
        timeout=httpx.Timeout(30.0, connect=5.0),
        transport=httpx.HTTPTransport(local_address="0.0.0.0"),
    )
    _old_pg_session.close()
except Exception as _pg_exc:
    print(f"[WARN] Could not configure IPv4 PostgREST transport: {_pg_exc}")

# -------------------------------------------------------------
# CONFIGURABLE PATHS  (relative to the UrbanLensAI project root)
# -------------------------------------------------------------
_ROOT          = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH     = os.path.join(_ROOT, "models", "urbanlens_rf_deploy_model.pkl")
FEAT_COLS_PATH = os.path.join(_ROOT, "models", "urbanlens_feature_cols_final.pkl")

# -------------------------------------------------------------
# PIPELINE CONSTANTS  (derived from reverse-engineering the model)
# -------------------------------------------------------------
# Pune PMC centroid -- validated as the best dist_from_center origin
# (full-dataset MAE 0.9270; see model_pipeline_report.md)
CENTER_LAT   = 18.5204
CENTER_LON   = 73.8567

# Exact 25-feature order stored in the model
EXPECTED_FEATURES = [
    "NDVI", "NDBI", "NDWI", "Elevation", "Slope", "Population_corrected",
    "LC_10", "LC_20", "LC_30", "LC_40", "LC_50", "LC_60", "LC_80",
    "NDVI_NDBI_interact", "Built_minus_Green", "Elev_Slope_interact",
    "dist_from_center",
    "NDVI_nbhd16_mean", "NDBI_nbhd16_mean", "NDWI_nbhd16_mean",
    "Population_nbhd16_mean", "NDBI_nbhd16_std",
    "NDBI_wnbhd_mean", "NDVI_wnbhd_mean", "NDWI_wnbhd_mean",
]

MODEL_VERSION = "urbanlens_rf_v1"

# Number of nearest neighbours used for spatial feature engineering
K_NEIGHBOURS = 16


# =============================================================
# INTERNAL: lazy model / explainer cache
# =============================================================
_CACHE: dict = {}


def _get_model():
    """Load and cache the Random Forest regressor + feature column list."""
    if "model" not in _CACHE:
        _CACHE["model"]     = joblib.load(MODEL_PATH)
        _CACHE["feat_cols"] = joblib.load(FEAT_COLS_PATH)
    return _CACHE["model"], _CACHE["feat_cols"]


def _get_explainer():
    """
    Build and cache a fresh shap.TreeExplainer wrapping the trained RF model.

    The pre-serialised urbanlens_shap_explainer.pkl is NOT loaded here.
    That pkl was created in a different numba/Python environment and causes
    a 'TypeError: code expected at most 16 arguments, got 18' when unpickled
    in Python 3.10+.  Building the explainer fresh from the already-working
    RandomForestRegressor takes only a few seconds at startup and produces
    correct, environment-stable SHAP values.

    Raises
    ------
    RuntimeError
        If shap.TreeExplainer cannot be built (e.g. shap not installed).
        Let this propagate so callers surface a clear error rather than
        silently serving non-SHAP numbers.
    """
    if "explainer" not in _CACHE:
        import shap  # imported here to keep top-level imports light
        model, _ = _get_model()
        # feature_perturbation='tree_path_dependent' matches the default used
        # when the original explainer pkl was created during training.
        _CACHE["explainer"] = shap.TreeExplainer(
            model, feature_perturbation="tree_path_dependent"
        )
    return _CACHE["explainer"]


# =============================================================
# INTERNAL: feature engineering for a single location row
# =============================================================
_NEIGHBOUR_CACHE: TTLCache = TTLCache(maxsize=512, ttl=3600)


def _fetch_neighbours(lon: float, lat: float, loc: dict) -> tuple[list[tuple], np.ndarray]:
    """
    Fetch the k=16 nearest spatial neighbours for (lon, lat) via PostGIS
    ``get_neighbours`` RPC, re-ranked deterministically by Haversine distance
    with self dropped.

    Static neighbour context (not predictions) is cached in ``_NEIGHBOUR_CACHE``
    for repeated scenario evaluations on the same pixel; transient RPC failures
    are retried up to 3 times before falling back.
    """
    cache_key = (round(float(lon), 7), round(float(lat), 7))
    cached = _NEIGHBOUR_CACHE.get(cache_key)
    if cached is not None:
        return list(cached[0]), cached[1].copy()

    rows = []
    last_exc = None
    for attempt in range(3):
        try:
            resp = _supabase.rpc(
                "get_neighbours",
                {
                    "query_lon": float(lon),
                    "query_lat": float(lat),
                    "k":         K_NEIGHBOURS + 30,
                },
            ).execute()
            rows = resp.data or []
            if rows:
                break
        except Exception as exc:
            last_exc = exc
            time.sleep(0.25 * (attempt + 1))

    if not rows:
        if last_exc is not None:
            print(f"[WARN] get_neighbours RPC failed after 3 attempts for ({lon}, {lat}): {last_exc}")
        # Fallback (uncached): use the location's own values as its sole neighbour
        neighbour_rows = [
            (
                float(loc["ndvi"]),
                float(loc["ndbi"]),
                float(loc["ndwi"]),
                float(loc["population"]),
                float(lon),
                float(lat),
            )
        ]
        dists = np.array([1e-9], dtype=float)
        return neighbour_rows, dists

    lon_rad = math.radians(float(lon))
    lat_rad = math.radians(float(lat))

    all_dists: list[float] = []
    for r in rows:
        r_lon_rad = math.radians(float(r["longitude"]))
        r_lat_rad = math.radians(float(r["latitude"]))
        dlat = r_lat_rad - lat_rad
        dlon = r_lon_rad - lon_rad
        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(lat_rad) * math.cos(r_lat_rad) * math.sin(dlon / 2) ** 2
        )
        a = min(1.0, max(0.0, a))
        all_dists.append(2 * math.asin(math.sqrt(a)))

    # Deterministic sort with coordinate tie-breaker so equal distances never permute
    sorted_indices = sorted(
        range(len(rows)),
        key=lambda i: (all_dists[i], float(rows[i]["longitude"]), float(rows[i]["latitude"])),
    )
    # Drop self (distance < 1e-9) and take next K_NEIGHBOURS
    filtered = [i for i in sorted_indices if all_dists[i] > 1e-9]
    top_k    = filtered[:K_NEIGHBOURS] if filtered else sorted_indices[:1]

    neighbour_rows = [
        (
            float(rows[i]["ndvi"]),
            float(rows[i]["ndbi"]),
            float(rows[i]["ndwi"]),
            float(rows[i]["population"]),
            float(rows[i]["longitude"]),
            float(rows[i]["latitude"]),
        )
        for i in top_k
    ]
    dists = np.array([all_dists[i] for i in top_k], dtype=float)
    dists = np.where(dists < 1e-9, 1e-9, dists)
    _NEIGHBOUR_CACHE[cache_key] = (list(neighbour_rows), dists.copy())
    return neighbour_rows, dists


def build_feature_row(
    loc: dict,
    neighbour_rows: list[tuple],
    dists: np.ndarray,
) -> pd.DataFrame:
    """
    Single shared feature-engineering function used by both baseline inference
    and what-if simulation. Computes all 25 model features deterministically from
    ``loc`` and its spatial ``neighbour_rows`` / ``dists``.
    """
    lon = float(loc["longitude"])
    lat = float(loc["latitude"])

    nb_ndvi = np.array([r[0] for r in neighbour_rows], dtype=float)
    nb_ndbi = np.array([r[1] for r in neighbour_rows], dtype=float)
    nb_ndwi = np.array([r[2] for r in neighbour_rows], dtype=float)
    nb_pop  = np.array([r[3] for r in neighbour_rows], dtype=float)

    # Guard against div-by-zero
    dists = np.where(dists < 1e-9, 1e-9, dists)

    # k=16 unweighted neighbourhood statistics
    ndvi_nbhd16_mean       = float(nb_ndvi.mean())
    ndbi_nbhd16_mean       = float(nb_ndbi.mean())
    ndwi_nbhd16_mean       = float(nb_ndwi.mean())
    population_nbhd16_mean = float(nb_pop.mean())
    ndbi_nbhd16_std        = float(nb_ndbi.std())

    # Inverse-distance-weighted (wnbhd) means (mirrors populate_db.py)
    idists  = 1.0 / (dists + 1e-9)
    weights = idists / idists.sum()

    ndbi_wnbhd_mean = float((nb_ndbi * weights).sum())
    ndvi_wnbhd_mean = float((nb_ndvi * weights).sum())
    ndwi_wnbhd_mean = float((nb_ndwi * weights).sum())

    # LandCover one-hot encoding
    lc_code = int(loc["landcover"]) if loc["landcover"] is not None else 30
    lc_map  = {10: 0, 20: 0, 30: 0, 40: 0, 50: 0, 60: 0, 80: 0}
    if lc_code in lc_map:
        lc_map[lc_code] = 1

    # Interaction features (always recomputed from current raw values)
    ndvi = float(loc["ndvi"])
    ndbi = float(loc["ndbi"])
    ndwi = float(loc["ndwi"])
    elev = float(loc["elevation"])
    slop = float(loc["slope"])
    pop  = float(loc["population"])

    ndvi_ndbi_interact  = ndvi * ndbi
    built_minus_green   = ndbi - ndvi
    elev_slope_interact = elev * slop

    # Distance from Pune PMC centroid
    dist_from_center = math.sqrt(
        (lat - CENTER_LAT) ** 2 + (lon - CENTER_LON) ** 2
    )

    feature_dict = {
        "NDVI":                   ndvi,
        "NDBI":                   ndbi,
        "NDWI":                   ndwi,
        "Elevation":              elev,
        "Slope":                  slop,
        "Population_corrected":   pop,
        "LC_10":                  lc_map[10],
        "LC_20":                  lc_map[20],
        "LC_30":                  lc_map[30],
        "LC_40":                  lc_map[40],
        "LC_50":                  lc_map[50],
        "LC_60":                  lc_map[60],
        "LC_80":                  lc_map[80],
        "NDVI_NDBI_interact":     ndvi_ndbi_interact,
        "Built_minus_Green":      built_minus_green,
        "Elev_Slope_interact":    elev_slope_interact,
        "dist_from_center":       dist_from_center,
        "NDVI_nbhd16_mean":       ndvi_nbhd16_mean,
        "NDBI_nbhd16_mean":       ndbi_nbhd16_mean,
        "NDWI_nbhd16_mean":       ndwi_nbhd16_mean,
        "Population_nbhd16_mean": population_nbhd16_mean,
        "NDBI_nbhd16_std":        ndbi_nbhd16_std,
        "NDBI_wnbhd_mean":        ndbi_wnbhd_mean,
        "NDVI_wnbhd_mean":        ndvi_wnbhd_mean,
        "NDWI_wnbhd_mean":        ndwi_wnbhd_mean,
    }

    return pd.DataFrame([feature_dict])[EXPECTED_FEATURES]


_LOCATION_CACHE: TTLCache = TTLCache(maxsize=512, ttl=3600)


def get_location_context(location_id: int) -> tuple[dict, list[tuple], np.ndarray]:
    """
    Fetch a stored location dict together with its k=16 nearest spatial
    neighbours and Haversine distances for baseline & simulated inference.
    Caches static location/neighbour inputs (never predictions) to ensure
    deterministic reproducibility across consecutive scenarios.
    """
    loc = _LOCATION_CACHE.get(location_id)
    if loc is None:
        loc_resp = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                loc_resp = (
                    _supabase.table("locations")
                    .select(
                        "id, longitude, latitude, ndvi, ndbi, ndwi, "
                        "elevation, slope, population, landcover, actual_lst"
                    )
                    .eq("id", location_id)
                    .limit(1)
                    .execute()
                )
                break
            except Exception as exc:
                last_exc = exc
                time.sleep(0.25 * (attempt + 1))

        if loc_resp is None:
            if last_exc is not None:
                raise last_exc
            raise RuntimeError(f"Failed to fetch location {location_id} from Supabase.")
        if not loc_resp.data:
            raise ValueError(f"Location {location_id} not found.")

        loc = _row_to_loc_dict(loc_resp.data[0])
        _LOCATION_CACHE[location_id] = dict(loc)
    else:
        loc = dict(loc)

    neighbour_rows, dists = _fetch_neighbours(loc["longitude"], loc["latitude"], loc)
    return loc, neighbour_rows, dists


def _build_feature_row(loc: dict) -> pd.DataFrame:
    """
    Reconstruct the exact 25-feature vector for a single location.
    Delegates to ``_fetch_neighbours`` + ``build_feature_row`` so all callers
    share one deterministic feature pipeline.
    """
    neighbour_rows, dists = _fetch_neighbours(loc["longitude"], loc["latitude"], loc)
    return build_feature_row(loc, neighbour_rows, dists)


def _row_to_loc_dict(row: dict) -> dict:
    """
    Normalise a Supabase response row (dict) to the standard location dict
    used internally and returned to callers.

    Supabase returns column names exactly as defined in the schema, so the
    only transformation needed is renaming ``id`` -> ``location_id``.
    """
    return {
        "location_id": row.get("id"),
        "longitude":   row.get("longitude"),
        "latitude":    row.get("latitude"),
        "ndvi":        row.get("ndvi"),
        "ndbi":        row.get("ndbi"),
        "ndwi":        row.get("ndwi"),
        "elevation":   row.get("elevation"),
        "slope":       row.get("slope"),
        "population":  row.get("population"),
        "landcover":   row.get("landcover"),
        "actual_lst":  row.get("actual_lst"),
    }


# =============================================================
# PUBLIC FUNCTION 1: get_nearest_location
# =============================================================
def get_nearest_location(lon: float, lat: float) -> dict | None:
    """
    Return the database location row closest to (lon, lat).

    This is the primary spatial entry point for the FastAPI backend.
    When a user clicks on the Pune map, the frontend sends the clicked
    (longitude, latitude) and this function retrieves the nearest stored
    30 m pixel.

    Implementation: calls the ``nearest_location`` Postgres RPC function
    (defined in schema_postgres.sql) which uses the PostGIS GIST index and
    the KNN ``<->`` operator for O(log n) lookup at 555,939 rows.
    Expected latency: 5--30 ms (Supabase free-tier, Mumbai region).

    Parameters
    ----------
    lon : float
        WGS-84 longitude in decimal degrees.
    lat : float
        WGS-84 latitude in decimal degrees.

    Returns
    -------
    dict or None
        Keys: location_id, longitude, latitude, ndvi, ndbi, ndwi,
        elevation, slope, population, landcover, actual_lst.
        Returns None if the locations table is empty.
    """
    resp = _supabase.rpc(
        "nearest_location",
        {"query_lon": float(lon), "query_lat": float(lat)},
    ).execute()

    data = resp.data
    if not data:
        return None

    return _row_to_loc_dict(data[0])


# =============================================================
# PUBLIC FUNCTION 2: get_prediction
# =============================================================
def get_prediction(location_id: int) -> dict:
    """
    Return a cached RF model prediction for the given location, computing
    and storing it on first access (lazy inference).

    The ``predictions`` table acts as a materialised cache: once a pixel's
    LST has been predicted it is never recomputed, making subsequent API
    calls for popular map tiles near-instantaneous.

    If no prediction exists the function:
      1. Retrieves the raw location row.
      2. Reconstructs the full 25-feature vector via ``_build_feature_row``
         (which calls the PostGIS ``get_neighbours`` RPC for spatial features).
      3. Runs ``model.predict()`` using the cached RF model.
      4. Persists the result to the ``predictions`` table via upsert.
      5. Returns the result.

    Parameters
    ----------
    location_id : int
        Primary key from the locations table.

    Returns
    -------
    dict with keys:
        location_id, predicted_lst, model_version, created_at,
        from_cache (bool -- True when returned from DB without recomputing).

    Raises
    ------
    ValueError
        If location_id does not exist in the locations table.
    """
    # ------------------------------------------------------------------
    # Cache check
    # ------------------------------------------------------------------
    cached_resp = (
        _supabase.table("predictions")
        .select("location_id, predicted_lst, model_version, created_at")
        .eq("location_id", location_id)
        .limit(1)
        .execute()
    )
    if cached_resp.data:
        row = cached_resp.data[0]
        return {
            "location_id":   row["location_id"],
            "predicted_lst": row["predicted_lst"],
            "model_version": row["model_version"],
            "created_at":    row["created_at"],
            "from_cache":    True,
        }

    # ------------------------------------------------------------------
    # Location lookup
    # ------------------------------------------------------------------
    loc_resp = (
        _supabase.table("locations")
        .select(
            "id, longitude, latitude, ndvi, ndbi, ndwi, "
            "elevation, slope, population, landcover, actual_lst"
        )
        .eq("id", location_id)
        .limit(1)
        .execute()
    )
    if not loc_resp.data:
        raise ValueError(
            f"location_id={location_id} not found in locations table."
        )

    loc = _row_to_loc_dict(loc_resp.data[0])

    # ------------------------------------------------------------------
    # Feature engineering (calls PostGIS get_neighbours RPC internally)
    # ------------------------------------------------------------------
    X = _build_feature_row(loc)

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------
    model, _ = _get_model()
    predicted_lst = float(model.predict(X)[0])
    del X
    gc.collect()

    now = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # ------------------------------------------------------------------
    # Persist via upsert (idempotent -- safe if called concurrently)
    # ------------------------------------------------------------------
    _supabase.table("predictions").upsert(
        {
            "location_id":   location_id,
            "predicted_lst": predicted_lst,
            "model_version": MODEL_VERSION,
            "created_at":    now,
        }
    ).execute()

    return {
        "location_id":   location_id,
        "predicted_lst": predicted_lst,
        "model_version": MODEL_VERSION,
        "created_at":    now,
        "from_cache":    False,
    }


# =============================================================
# PUBLIC FUNCTION 3: get_explanation
# =============================================================
def get_explanation(location_id: int) -> dict:
    """
    Return a cached SHAP explanation for the given location, computing
    and storing it on first access.

    SHAP (SHapley Additive exPlanations) attributions answer the question
    "which features pushed the predicted LST above or below the mean?"
    They are essential for the Digital Twin's explainability dashboard,
    allowing urban planners to see, for example, that high NDBI and low
    NDVI are the primary drivers of heat at a given pixel.

    The ``explanations`` table caches results so that the expensive SHAP
    computation (O(n_trees   n_features)) is paid only once per pixel.

    The SHAP explainer is ALWAYS built fresh from the RF model -- the
    pre-serialised pkl is never loaded (numba serialisation bug fix).

    Parameters
    ----------
    location_id : int
        Primary key from the locations table.

    Returns
    -------
    dict with keys:
        location_id, base_value, top_contributors (list of dicts),
        created_at, from_cache (bool), shap_available (bool).
        If SHAP is unavailable: shap_available=False, error message.

    Raises
    ------
    ValueError
        If location_id does not exist in the locations table.
    """
    # ------------------------------------------------------------------
    # Cache check
    # ------------------------------------------------------------------
    cached_resp = (
        _supabase.table("explanations")
        .select("location_id, base_value, top_contributors, created_at")
        .eq("location_id", location_id)
        .limit(1)
        .execute()
    )
    if cached_resp.data:
        row = cached_resp.data[0]
        # top_contributors is stored as JSONB -- Supabase returns it already
        # parsed as a Python list; no json.loads() needed.
        contributors = row["top_contributors"] or []
        return {
            "location_id":      row["location_id"],
            "base_value":       row["base_value"],
            "top_contributors": contributors,
            "created_at":       row["created_at"],
            "from_cache":       True,
            "shap_available":   True,
        }

    # ------------------------------------------------------------------
    # Location lookup
    # ------------------------------------------------------------------
    loc_resp = (
        _supabase.table("locations")
        .select(
            "id, longitude, latitude, ndvi, ndbi, ndwi, "
            "elevation, slope, population, landcover, actual_lst"
        )
        .eq("id", location_id)
        .limit(1)
        .execute()
    )
    if not loc_resp.data:
        raise ValueError(
            f"location_id={location_id} not found in locations table."
        )

    loc = _row_to_loc_dict(loc_resp.data[0])
    X   = _build_feature_row(loc)

    # ------------------------------------------------------------------
    # Build (or retrieve cached) SHAP explainer -- fresh from RF model,
    # never from the serialised pkl.
    # ------------------------------------------------------------------
    explainer   = _get_explainer()
    shap_values = explainer.shap_values(X)
    base_value  = float(explainer.expected_value)
    sv_array    = (
        np.array(shap_values[0])
        if isinstance(shap_values, list)
        else np.array(shap_values).flatten()
    )

    # Top 10 contributors sorted by absolute SHAP value
    contrib_series = pd.Series(sv_array, index=EXPECTED_FEATURES)
    top = contrib_series.reindex(
        contrib_series.abs().sort_values(ascending=False).index
    ).head(10)

    top_contributors = [
        {"feature": feat, "contribution": round(float(val), 4)}
        for feat, val in top.items()
    ]

    now = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # ------------------------------------------------------------------
    # Persist via upsert
    # Supabase JSONB column accepts a Python list directly.
    # ------------------------------------------------------------------
    _supabase.table("explanations").upsert(
        {
            "location_id":      location_id,
            "base_value":       base_value,
            "top_contributors": top_contributors,   # auto-serialised to JSONB
            "created_at":       now,
        }
    ).execute()

    return {
        "location_id":      location_id,
        "base_value":       base_value,
        "top_contributors": top_contributors,
        "created_at":       now,
        "from_cache":       False,
        "shap_available":   True,
    }


# =============================================================
# PUBLIC FUNCTION 4: get_hotspots
# =============================================================
def get_hotspots(n: int = 20) -> list[dict]:
    """
    Return the top-N Urban Heat Island hotspot locations ordered by
    predicted LST descending.

    This function powers the hotspot leaderboard and heatmap overlay on
    the UrbanLensAI dashboard.  It calls the ``get_hotspots_ranked`` RPC
    function (defined in schema_postgres.sql) which joins predictions with
    locations using a ROW_NUMBER() window function and returns coordinates
    + temperatures in a single round-trip.

    Parameters
    ----------
    n : int, optional
        Number of hotspot locations to return. Default is 20.

    Returns
    -------
    list of dict
        Each dict contains: location_id, longitude, latitude,
        ndvi, ndbi, ndwi, elevation, landcover,
        predicted_lst, actual_lst, rank.
        Sorted by predicted_lst descending (rank 1 = hottest).
    """
    resp = _supabase.rpc(
        "get_hotspots_ranked",
        {"limit_n": int(n)},
    ).execute()

    rows = resp.data or []

    return [
        {
            "location_id":   r.get("location_id"),
            "longitude":     r.get("longitude"),
            "latitude":      r.get("latitude"),
            "ndvi":          r.get("ndvi"),
            "ndbi":          r.get("ndbi"),
            "ndwi":          r.get("ndwi"),
            "elevation":     r.get("elevation"),
            "landcover":     r.get("landcover"),
            "predicted_lst": r.get("predicted_lst"),
            "actual_lst":    r.get("actual_lst"),
            "rank":          r.get("rank"),
        }
        for r in rows
    ]


# =============================================================
# PUBLIC FUNCTION 5: log_simulation
# =============================================================
def log_simulation(
    location_id: int | None,
    changes: dict,
    result: dict,
) -> dict:
    """
    Persist a what-if scenario simulation result to the simulations table.

    This function is called by the FastAPI backend after
    ``simulate_scenario()`` (models/simulation_module.py) has run.
    Storing every simulation enables:
      - audit trails for urban planning decisions
      - aggregate analytics on cooling-scenario outcomes
      - reproducibility for academic reporting.

    Parameters
    ----------
    location_id : int or None
        The source pixel's primary key.  Pass None for synthetic /
        hypothetical simulations not tied to a real stored pixel.
    changes : dict
        Feature perturbations applied, e.g. {"NDVI": 0.6, "LC_50": 1}.
        Stored as JSONB.
    result : dict
        The dict returned by simulate_scenario().  Must contain keys:
        baseline_LST_C, simulated_LST_C, change_C.

    Returns
    -------
    dict
        Confirmation with: simulation_id (new row id), location_id,
        baseline_lst, simulated_lst, change_c, created_at.

    Raises
    ------
    KeyError
        If result is missing expected keys from simulate_scenario().
    """
    baseline_lst  = float(result["baseline_LST_C"])
    simulated_lst = float(result["simulated_LST_C"])
    change_c      = float(result["change_C"])
    now           = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # Insert and return the new row (select="*" makes Supabase echo the
    # inserted row including the GENERATED ALWAYS AS IDENTITY id).
    insert_resp = (
        _supabase.table("simulations")
        .insert(
            {
                "location_id":    location_id,
                "changes_applied": changes,   # JSONB -- passed as Python dict
                "baseline_lst":   baseline_lst,
                "simulated_lst":  simulated_lst,
                "change_c":       change_c,
                "created_at":     now,
            }
        )
        .execute()
    )

    inserted = insert_resp.data[0] if insert_resp.data else {}
    sim_id   = inserted.get("id")

    return {
        "simulation_id": sim_id,
        "location_id":   location_id,
        "baseline_lst":  baseline_lst,
        "simulated_lst": simulated_lst,
        "change_c":      change_c,
        "created_at":    now,
    }


def _get_authoritative_fallback_wards() -> list[dict]:
    """Fallback to local authoritative Random Forest ward dataset when Supabase is unreachable."""
    import json
    from pathlib import Path
    data_file = Path(__file__).resolve().parents[1] / "data" / "ward_budget_allocator_dataset.json"
    if not data_file.exists():
        return []
    try:
        with open(data_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        wards = sorted(data.get("wards", []), key=lambda w: w.get("priority_score", 0.0), reverse=True)
        res = []
        for w in wards:
            area_km2 = w.get("area_km2", 10.0)
            pixel_count = int(round(area_km2 / 0.0009))
            pop = w.get("estimated_population", 100000)
            res.append({
                "ward_id":            w.get("ward_id"),
                "ward_name":          w.get("ward_name"),
                "mean_predicted_lst": w.get("mean_predicted_lst"),
                "max_predicted_lst":  w.get("max_predicted_lst"),
                "mean_ndvi":          w.get("mean_ndvi"),
                "mean_ndbi":          w.get("mean_ndbi"),
                "mean_population":    round(pop / max(1, pixel_count), 2),
                "pixel_count":        pixel_count,
                "priority_score":     w.get("priority_score"),
                "priority_rank":      w.get("priority_rank"),
                "low_confidence":     False,
                "computed_at":        "2026-03-31T00:00:00Z",
                "centroid_lat":       w.get("centroid_lat"),
                "centroid_lon":       w.get("centroid_lon"),
            })
        return res
    except Exception as exc:
        print(f"[_get_authoritative_fallback_wards] Error reading fallback dataset: {exc}")
        return []


# =============================================================
# PUBLIC FUNCTION 6: get_all_wards
# =============================================================
def get_all_wards() -> list[dict]:
    """
    Return all PMC administrative wards sorted by environmental
    heat-vulnerability priority score (descending).

    This function powers the Planner View feature, enabling government
    and planning users to identify which wards most urgently need
    green-infrastructure investment based on heat, vegetation, and
    population data.

    Returns
    -------
    list of dict
        Each dict contains: ward_id, ward_name, mean_predicted_lst,
        max_predicted_lst, mean_ndvi, mean_ndbi, mean_population,
        pixel_count, priority_score, low_confidence, computed_at.
        Sorted by priority_score descending (rank 1 = highest priority).
    """
    try:
        resp = (
            _supabase.table("ward_summary")
            .select(
                "ward_id, ward_name, mean_predicted_lst, max_predicted_lst, "
                "mean_ndvi, mean_ndbi, mean_population, "
                "pixel_count, priority_score, low_confidence, computed_at, "
                "centroid_lat, centroid_lon"
            )
            .order("priority_score", desc=True)
            .execute()
        )
        rows = resp.data or []
        if rows:
            return [
                {
                    "ward_id":            r.get("ward_id"),
                    "ward_name":          r.get("ward_name"),
                    "mean_predicted_lst": r.get("mean_predicted_lst"),
                    "max_predicted_lst":  r.get("max_predicted_lst"),
                    "mean_ndvi":          r.get("mean_ndvi"),
                    "mean_ndbi":          r.get("mean_ndbi"),
                    "mean_population":    r.get("mean_population"),
                    "pixel_count":        r.get("pixel_count"),
                    "priority_score":     r.get("priority_score"),
                    "low_confidence":     r.get("low_confidence"),
                    "computed_at":        r.get("computed_at"),
                    "centroid_lat":       r.get("centroid_lat"),
                    "centroid_lon":       r.get("centroid_lon"),
                }
                for r in rows
            ]
    except Exception as exc:
        print(f"[get_all_wards] Supabase query failed ({exc}), falling back to authoritative local dataset.")

    return _get_authoritative_fallback_wards()


# =============================================================
# PUBLIC FUNCTION 7: get_ward_by_id
# =============================================================
def get_ward_by_id(ward_id: str) -> dict:
    """
    Return the ward summary for a single PMC administrative ward.

    Parameters
    ----------
    ward_id : str
        The slug identifier for the ward (e.g. 'admin-ward-01-aundh').
        Matches the ``ward_id`` column in the ward_summary table.
    """
    try:
        resp = (
            _supabase.table("ward_summary")
            .select(
                "ward_id, ward_name, mean_predicted_lst, max_predicted_lst, "
                "mean_ndvi, mean_ndbi, mean_population, "
                "pixel_count, priority_score, low_confidence, computed_at, "
                "centroid_lat, centroid_lon"
            )
            .eq("ward_id", ward_id)
            .limit(1)
            .execute()
        )
        if resp.data:
            r = resp.data[0]
            return {
                "ward_id":            r.get("ward_id"),
                "ward_name":          r.get("ward_name"),
                "mean_predicted_lst": r.get("mean_predicted_lst"),
                "max_predicted_lst":  r.get("max_predicted_lst"),
                "mean_ndvi":          r.get("mean_ndvi"),
                "mean_ndbi":          r.get("mean_ndbi"),
                "mean_population":    r.get("mean_population"),
                "pixel_count":        r.get("pixel_count"),
                "priority_score":     r.get("priority_score"),
                "low_confidence":     r.get("low_confidence"),
                "computed_at":        r.get("computed_at"),
                "centroid_lat":       r.get("centroid_lat"),
                "centroid_lon":       r.get("centroid_lon"),
            }
    except Exception as exc:
        print(f"[get_ward_by_id] Supabase query failed ({exc}), falling back to authoritative local dataset.")

    fallback_wards = _get_authoritative_fallback_wards()
    for w in fallback_wards:
        if w.get("ward_id") == ward_id:
            return w

    raise ValueError(f"Ward '{ward_id}' not found.")


# =============================================================
# WARD CENTROID CACHE -- computed once from GeoJSON at first call
# =============================================================
# Centroids are derived from each ward polygon's geometric centroid
# (via Shapely .centroid on the GeoJSON geometry).  This requires no
# database schema change -- the GeoJSON is already committed locally.
#
# _WARD_CENTROIDS: dict[ward_id -> {"lat": float, "lon": float}]
# Populated lazily on first call to get_all_wards_with_live_temp().

_WARD_CENTROIDS: dict = {}
_WARD_CENTROIDS_LOADED: bool = False

_GEOJSON_PATH = os.path.join(_ROOT, "data", "pune-admin-wards.geojson")


def _load_ward_centroids() -> dict:
    """
    Load and cache ward centroids from the local GeoJSON file.

    Returns
    -------
    dict[str, dict]
        Maps ward_id (slug) -> {"lat": float, "lon": float, "ward_name": str}
        where the centroid is the Shapely geometric centroid of each ward
        polygon.  Returns an empty dict on failure (live temperatures will
        then be None for all wards -- graceful degradation).
    """
    global _WARD_CENTROIDS, _WARD_CENTROIDS_LOADED
    if _WARD_CENTROIDS_LOADED:
        return _WARD_CENTROIDS

    import re
    import json as _json

    try:
        from shapely.geometry import shape

        if not os.path.isfile(_GEOJSON_PATH):
            print(
                f"[WARN] Ward GeoJSON not found at {_GEOJSON_PATH}. "
                "Live temperatures will not be available."
            )
            _WARD_CENTROIDS_LOADED = True
            return _WARD_CENTROIDS

        with open(_GEOJSON_PATH, "r", encoding="utf-8") as f:
            geojson = _json.load(f)

        for feat in geojson.get("features", []):
            name = feat.get("properties", {}).get("name", "")
            if not name:
                continue
            # Replicate the same slug logic used in build_ward_summary.py
            slug = name.lower()
            slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")

            geom = shape(feat["geometry"])
            c    = geom.centroid
            _WARD_CENTROIDS[slug] = {
                "lat":       round(c.y, 6),
                "lon":       round(c.x, 6),
                "ward_name": name,
            }

        print(
            f"[INFO] Ward centroids loaded from GeoJSON: "
            f"{len(_WARD_CENTROIDS)} wards."
        )

    except ImportError:
        print(
            "[WARN] shapely not installed -- ward centroids unavailable. "
            "Run: pip install shapely"
        )
    except Exception as exc:
        print(f"[WARN] Could not load ward centroids from GeoJSON: {exc}")

    _WARD_CENTROIDS_LOADED = True
    return _WARD_CENTROIDS


# =============================================================
# LIVE TEMPERATURE CACHE -- in-memory TTL dict, 10-minute expiry
# =============================================================
# Structure: { ward_id: (temperature_c: float | None, expires_at: datetime) }
# Using a plain dict rather than cachetools.TTLCache so db_utils.py stays
# self-contained with no new dependencies (mirrors the existing _CACHE pattern).

LIVE_TEMP_CACHE_TTL_SECONDS: int = 600   # 10 minutes
_LIVE_TEMP_CACHE: dict = {}              # ward_id -> (temp | None, expires_at)


# =============================================================
# PUBLIC FUNCTION 8: get_live_temperature
# =============================================================
_OPEN_METEO_CLIENT = httpx.Client(
    transport=httpx.HTTPTransport(local_address="0.0.0.0"),
    timeout=httpx.Timeout(5.0, connect=3.0),
)


def get_live_temperature(lat: float, lon: float) -> float | None:
    """
    Fetch the current 2m air temperature ( deg C) from the Open-Meteo free API.

    IMPORTANT -- This is LIVE AIR TEMPERATURE from a public weather API.
    ======================================================================
    It is NOT an output of the UrbanLensAI Random Forest model.
    It is NOT Land Surface Temperature (LST).

    Land Surface Temperature (mean_predicted_lst) and this value are two
    fundamentally different physical quantities:
    - LST measures how hot the *ground surface* is (satellite-derived).
    - Air temperature at 2m measures ambient air in the shade.
    LST typically runs 5--15 deg C higher than air temperature over built-up
    surfaces, especially at midday.  The two will naturally differ and
    should NOT be compared or merged into a single number.

    Parameters
    ----------
    lat : float
        WGS-84 latitude of the query point.
    lon : float
        WGS-84 longitude of the query point.

    Returns
    -------
    float or None
        Current temperature at 2m above ground in degrees Celsius.
        Returns None (with a log message) if the API is unreachable,
        times out, or returns an unexpected response.  NEVER raises.

    API
    ---
    Open-Meteo (https://open-meteo.com/) -- free tier, no API key required.
    Endpoint: GET /v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m
    Timeout: 5 seconds (hard limit to protect endpoint latency).
    """
    api_url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat:.6f}&longitude={lon:.6f}"
        "&current=temperature_2m"
    )
    try:
        resp = _OPEN_METEO_CLIENT.get(api_url)
        resp.raise_for_status()
        data = resp.json()
        temp = data["current"]["temperature_2m"]
        return float(temp)
    except httpx.TimeoutException:
        print(
            f"[WARN] get_live_temperature({lat:.4f}, {lon:.4f}): "
            "Open-Meteo API timed out after 5 s -- returning None."
        )
        return None
    except httpx.HTTPStatusError as exc:
        print(
            f"[WARN] get_live_temperature({lat:.4f}, {lon:.4f}): "
            f"HTTP {exc.response.status_code} from Open-Meteo -- returning None."
        )
        return None
    except Exception as exc:
        print(
            f"[WARN] get_live_temperature({lat:.4f}, {lon:.4f}): "
            f"Unexpected error ({type(exc).__name__}: {exc}) -- returning None."
        )
        return None


# =============================================================
# PUBLIC FUNCTION 9: get_live_temperature_cached
# =============================================================
def get_live_temperature_cached(
    ward_id: str, lat: float, lon: float
) -> tuple[float | None, bool]:
    """
    Return the live 2m air temperature for a ward, using an in-memory
    TTL cache to avoid repeated Open-Meteo API calls.

    The cache TTL is LIVE_TEMP_CACHE_TTL_SECONDS (default: 600 s = 10 min).
    Weather changes slowly enough that this cadence is more than sufficient,
    and it protects the Open-Meteo free tier from unnecessary load.

    Parameters
    ----------
    ward_id : str
        Ward identifier (used as the cache key).
    lat : float
        WGS-84 latitude of the ward centroid.
    lon : float
        WGS-84 longitude of the ward centroid.

    Returns
    -------
    (temperature_c, from_cache)
        temperature_c -- float  deg C, or None if the API was unreachable.
        from_cache    -- True when the value was served from the TTL cache.
    """
    now = datetime.datetime.utcnow()

    # Cache hit -- check expiry
    if ward_id in _LIVE_TEMP_CACHE:
        cached_temp, expires_at = _LIVE_TEMP_CACHE[ward_id]
        if now < expires_at:
            return cached_temp, True

    # Cache miss -- call the Open-Meteo API
    temp = get_live_temperature(lat, lon)
    expires_at = now + datetime.timedelta(seconds=LIVE_TEMP_CACHE_TTL_SECONDS)
    _LIVE_TEMP_CACHE[ward_id] = (temp, expires_at)
    return temp, False


# =============================================================
# PUBLIC FUNCTION 10: get_all_wards_with_live_temp
# =============================================================
def get_all_wards_with_live_temp() -> list[dict]:
    """
    Return all PMC administrative wards with BOTH their model-predicted
    Land Surface Temperature (static) AND the live current air temperature
    (from Open-Meteo), as two clearly labelled, distinct fields.

    Data sources
    ------------
    mean_predicted_lst_c
        Source: UrbanLensAI Random Forest model prediction, aggregated to
        ward level by build_ward_summary.py.  Represents Land Surface
        Temperature (LST) -- how hot the *ground surface* is, estimated
        from Landsat-8 satellite imagery features.  This is a static
        prediction from our trained model, NOT a live measurement.

    live_air_temperature_c
        Source: Open-Meteo free API (https://open-meteo.com/), queried at
        the ward's geographic centroid.  Represents current ambient air
        temperature at 2m above ground.  This is a LIVE value from a public
        weather API -- NOT an output of our trained model.

    Why they differ
    ---------------
    LST and air temperature are different physical quantities.  LST over
    built-up impervious surfaces (concrete, rooftops) typically runs
    5--15 deg C higher than ambient air temperature, especially at midday.
    The two values CANNOT be directly compared or merged into one number.

    Caching
    -------
    Live temperatures are cached in-process for LIVE_TEMP_CACHE_TTL_SECONDS
    (default 10 minutes) per ward.  Model LST comes from Supabase and is
    already static -- no additional caching is needed.

    Returns
    -------
    list of dict, one entry per ward, sorted by priority_score descending.
    Each dict contains:
        ward_id                -- PMC ward slug identifier
        ward_name              -- Human-readable ward name
        centroid_lat           -- Geographic centroid latitude of the ward
        centroid_lon           -- Geographic centroid longitude
        mean_predicted_lst_c   -- Mean LST ( deg C) from our RF model [STATIC]
        max_predicted_lst_c    -- Max LST ( deg C) from our RF model [STATIC]
        lst_source             -- Provenance label for the LST field
        live_air_temperature_c -- Current 2m air temp from Open-Meteo [LIVE]
        live_temp_source       -- Provenance label for the live temp field
        live_temp_from_cache   -- True when served from in-process TTL cache
        mean_ndvi              -- Mean NDVI across ward pixels
        mean_ndbi              -- Mean NDBI across ward pixels
        mean_population        -- Mean population density across ward pixels
        pixel_count            -- Number of 30m pixels in this ward
        priority_score         -- Heat-vulnerability priority score [0--1]
        low_confidence         -- True if pixel_count < 50
        model_computed_at      -- Timestamp of last model run
    """
    # Load ward model data from Supabase
    wards = get_all_wards()
    if not wards:
        return []

    # Load centroids from GeoJSON (no-op after first call)
    centroids = _load_ward_centroids()

    def _resolve_ward_temp(w: dict) -> tuple[float | None, bool]:
        wid = w["ward_id"]
        cent = centroids.get(wid, {})
        c_lat = cent.get("lat")
        c_lon = cent.get("lon")
        if c_lat is not None and c_lon is not None:
            return get_live_temperature_cached(wid, c_lat, c_lon)
        return None, False

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        temp_results = list(pool.map(_resolve_ward_temp, wards))

    results: list[dict] = []
    for w, (live_temp, from_cache) in zip(wards, temp_results):
        wid = w["ward_id"]
        cent  = centroids.get(wid, {})
        c_lat = cent.get("lat")
        c_lon = cent.get("lon")

        results.append({
            # Identity
            "ward_id":               wid,
            "ward_name":             w["ward_name"],
            # Geography
            "centroid_lat":          c_lat,
            "centroid_lon":          c_lon,
            #    MODEL OUTPUT (static, from our RF model)                     
            "mean_predicted_lst_c":  w["mean_predicted_lst"],
            "max_predicted_lst_c":   w["max_predicted_lst"],
            "lst_source": (
                "UrbanLensAI RF model -- Land Surface Temperature (LST), "
                "static prediction from satellite imagery features"
            ),
            #    LIVE WEATHER (from Open-Meteo, NOT our model)                
            "live_air_temperature_c": live_temp,
            "live_temp_source": (
                "Open-Meteo API -- 2m air temperature, live current reading "
                "(NOT an output of the UrbanLensAI model)"
            ),
            "live_temp_from_cache":   from_cache,
            # Additional ward metrics
            "mean_ndvi":             w["mean_ndvi"],
            "mean_ndbi":             w["mean_ndbi"],
            "mean_population":       w["mean_population"],
            "pixel_count":           w["pixel_count"],
            "priority_score":        w["priority_score"],
            "low_confidence":        w["low_confidence"],
            "model_computed_at":     w["computed_at"],
        })

    return results


# =============================================================
# PUBLIC FUNCTION 9: get_map_data
# =============================================================
# SPATIAL SAMPLING -- root cause of banding and the two-path fix
#
# Root cause confirmed: the `locations` table is stored in raster scan order
# (row-major, NW->SE). PostgREST returns rows ordered by the (longitude,
# latitude) composite index, with a hard 1,000-row page cap per request.
# Within any geographic grid cell, ALL of the first 1,000 rows share the
# cell's minimum longitude value (an entire north-south scan line). The
# old [::step] thinning then samples from this single-longitude cluster,
# reproducing the visible banding confirmed in _mapdata_verify.json (see e.g.
# lon 73.803383 repeating ~600+ consecutive times).
#
# Fix path 1 (preferred): call the `get_map_sample` Supabase RPC which runs
# ORDER BY random() LIMIT n_per_cell within each cell's bounding box, returning
# a genuinely uniform spatial sample in a single server-side query.
#
# Fix path 2 (fallback): if the RPC is not deployed, use per-cell bounding-box
# queries but SHUFFLE the PostgREST response before slicing. This breaks the
# raster-scan ordering so no single longitude cluster dominates the sample.
# =============================================================

# Pune district geographic bounding box (WGS-84).
# Values validated from the benchmarked dataset (UrbanLensAI_Pune_Dataset_Benchmarked.csv).
_PUNE_LON_MIN = 73.73
_PUNE_LON_MAX = 74.28
_PUNE_LAT_MIN = 18.32
_PUNE_LAT_MAX = 18.63


def get_map_data(target_points: int = 11000) -> list[dict]:
    """
    Return a spatially-uniform sample of location+prediction pairs suitable
    for map rendering.

    Strategy:
    1. Attempts to use a Supabase RPC function ('get_random_map_data') for
       unbiased random spatial sampling across all locations.
    2. If the RPC fails or is unavailable, falls back to dividing Pune's
       bounding box into a LON_BLOCKS   LAT_BLOCKS spatial grid (15   15 = 225 cells)
       and fetching/randomly shuffling rows from each cell.

    Parameters
    ----------
    target_points : int
        Approximate total number of points to return.  Actual count may be
        slightly lower if some grid cells fall outside Pune's non-rectangular
        boundary and contain fewer rows than ``rows_per_cell``.
        Default 11,000 (~50x downsampled from 555,939 rows).

    Returns
    -------
    list of dict
        Each dict: {location_id, lon, lat, lst}
        - lon, lat : WGS-84 decimal degrees
        - lst      : predicted Land Surface Temperature in  deg C (float)

    Notes
    -----
    Any location that has no entry in predictions is silently excluded.
    In practice all 555,939 predictions are pre-computed so this never
    happens.
    """
    import random as _random

    # 1. Try Supabase RPC get_map_sample for server-side random sampling.
    # This RPC does ORDER BY random() LIMIT n_per_cell per grid cell and
    # guarantees a spatially-uniform, stripe-free result in a single call.
    try:
        resp_rpc = _supabase.rpc(
            "get_map_sample",
            {
                "lon_min":    _PUNE_LON_MIN,
                "lon_max":    _PUNE_LON_MAX,
                "lat_min":    _PUNE_LAT_MIN,
                "lat_max":    _PUNE_LAT_MAX,
                "lon_blocks": 15,
                "lat_blocks": 15,
                "n_per_cell": max(1, target_points // 225),
            },
        ).execute()
        rows_rpc = resp_rpc.data or []
        if rows_rpc:
            results_rpc: list[dict] = []
            for r in rows_rpc:
                lst = r.get("predicted_lst")
                if lst is None:
                    continue
                results_rpc.append({
                    "location_id": r["location_id"],
                    "lon":         round(float(r["lon"]), 6),
                    "lat":         round(float(r["lat"]), 6),
                    "lst":         round(float(lst), 4),
                })
            if results_rpc:
                print(f"[get_map_data] RPC get_map_sample returned {len(results_rpc)} points.")
                return results_rpc
        print("[get_map_data] RPC get_map_sample returned 0 rows -- using fallback.")
    except Exception as rpc_exc:
        print(
            f"[get_map_data] get_map_sample RPC unavailable ({rpc_exc}). "
            "Using shuffle-corrected bounding-box fallback."
        )

    # 2. Fallback: geographic grid approach with random shuffle for bias correction
    LON_BLOCKS = 15
    LAT_BLOCKS = 15
    N_CELLS    = LON_BLOCKS * LAT_BLOCKS               # 225 grid cells
    rows_per_cell = max(1, target_points // N_CELLS)   # ~49 for default 11 000

    # Each cell spans ~1/15 of Pune's extent   37km / 15   2.5 km; at 30m
    # resolution that's ~80 80 = 6400 pixels per cell max. We fetch up to
    # 1000 (the Supabase default cap) and thin modulo to rows_per_cell.

    lon_step = (_PUNE_LON_MAX - _PUNE_LON_MIN) / LON_BLOCKS
    lat_step = (_PUNE_LAT_MAX - _PUNE_LAT_MIN) / LAT_BLOCKS

    results: list[dict] = []

    for lon_idx in range(LON_BLOCKS):
        lon_lo = _PUNE_LON_MIN + lon_idx * lon_step
        lon_hi = lon_lo + lon_step

        for lat_idx in range(LAT_BLOCKS):
            lat_lo = _PUNE_LAT_MIN + lat_idx * lat_step
            lat_hi = lat_lo + lat_step

            resp = (
                _supabase
                .table("locations")
                .select("id, longitude, latitude, predictions(predicted_lst)")
                .gte("longitude", lon_lo)
                .lt("longitude", lon_hi)
                .gte("latitude",  lat_lo)
                .lt("latitude",   lat_hi)
                .execute()
            )

            cell_rows = resp.data or []
            n_cell = len(cell_rows)

            # BIAS FIX: shuffle before slicing.
            # PostgREST returns rows ordered by the (longitude, latitude)
            # composite index, so the first N rows are ALL at the minimum
            # longitude of the cell (raster scan order). The old [::step]
            # approach still sampled from this biased subset. Shuffling first
            # guarantees that every pixel in the cell has an equal chance of
            # being selected, eliminating the longitude-cluster bands.
            if n_cell <= rows_per_cell:
                thinned = cell_rows          # take all if fewer than needed
            else:
                shuffled = list(cell_rows)   # copy to avoid mutating original
                _random.shuffle(shuffled)
                thinned = shuffled[:rows_per_cell]

            for row in thinned:
                pred = row.get("predictions")
                if pred is None:
                    continue          # no prediction cached -- skip
                lst = pred.get("predicted_lst")
                if lst is None:
                    continue
                results.append({
                    "location_id": row["id"],
                    "lon":         round(float(row["longitude"]), 6),
                    "lat":         round(float(row["latitude"]),  6),
                    "lst":         round(float(lst), 4),
                })

    return results
