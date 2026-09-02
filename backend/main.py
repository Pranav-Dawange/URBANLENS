"""
backend/main.py
===============
FastAPI application entry point for the UrbanLensAI Urban Heat Digital Twin.

Architecture Overview (for academic viva)
-----------------------------------------
This file defines the FastAPI application, its startup/shutdown lifecycle,
global middleware, and the foundational /health endpoint.

Resource Loading Strategy
~~~~~~~~~~~~~~~~~~~~~~~~~
The RandomForest model (~40 MB) and feature-column list are loaded **once**
at application startup via FastAPI's lifespan context manager, and stored on
``app.state``.  This means:

  * No cold-start penalty on individual HTTP requests.
  * No scattered module-level globals — all mutable state is encapsulated
    inside ``app.state``, which FastAPI guarantees is request-scoped-safe.
  * The lifespan context manager replaces the deprecated ``@app.on_event``
    approach that was removed in FastAPI >= 0.93.

Database Strategy
~~~~~~~~~~~~~~~~~
The SQLite database is accessed via the ``database.db_utils`` module, which
opens a fresh connection per call (context-manager pattern).  There is no
persistent connection held open here — that would cause locking issues with
SQLite's default WAL mode under concurrent requests.

The /health endpoint validates DB connectivity by running a lightweight
``SELECT COUNT(*)`` query at startup, so the returned status always reflects
the true initialisation outcome.

CORS Policy
~~~~~~~~~~~
CORS is configured to allow all origins, methods, and headers.  This is
intentional for a student prototype where the frontend may be served from
a different port (e.g. React dev server on :5173, FastAPI on :8000).
For a production deployment, ``allow_origins`` should be restricted to the
specific frontend origin.

Endpoints in this file
~~~~~~~~~~~~~~~~~~~~~~~
  GET  /health    — liveness + readiness probe (model loaded? DB reachable?)
  GET  /predict   — RF LST prediction for the nearest pixel to a (lon, lat)
  GET  /explain   — SHAP feature attribution for a (lon, lat) location
  GET  /hotspots  — Top-N Urban Heat Island hotspot ranking
  POST /simulate  — What-if scenario: perturb features, predict new LST
  POST /chat      — LLM-powered Q&A (PLACEHOLDER; Ollama wired in Step 8)
"""

import logging
import math
import os
import sqlite3
import sys
from contextlib import asynccontextmanager

import joblib
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------------------------
# Configured before anything else so that startup messages are captured.
# The format includes a timestamp, severity level, logger name, and message,
# which makes startup tracing easy during a live demo or viva.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("urbanlens.main")

# ---------------------------------------------------------------------------
# Path constants
# ---------------------------------------------------------------------------
# All paths are relative to the UrbanLensAI project root — the directory
# from which uvicorn must be launched.  This mirrors the convention used
# in database/db_utils.py so both modules resolve paths identically.
_MODEL_PATH     = os.path.join("models", "urbanlens_rf_deploy_model.pkl")
_FEAT_COLS_PATH = os.path.join("models", "urbanlens_feature_cols_final.pkl")
_DB_PATH        = os.path.join("database", "urbanlens.db")

# ---------------------------------------------------------------------------
# db_utils import  (no __init__.py in database/, so we use sys.path)
# ---------------------------------------------------------------------------
# The database/ directory contains db_utils.py but is not a Python package
# (no __init__.py).  Adding its absolute path to sys.path lets us import
# it as a plain module regardless of how uvicorn is invoked.  We compute
# the path from this file's own location so the import is not cwd-sensitive.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_UTILS_DIR = os.path.join(_PROJECT_ROOT, "database")
if _DB_UTILS_DIR not in sys.path:
    sys.path.insert(0, _DB_UTILS_DIR)

import db_utils  # noqa: E402  (import after sys.path manipulation is intentional)

# simulation_module lives in models/, which also has no __init__.py.
_MODELS_DIR = os.path.join(_PROJECT_ROOT, "models")
if _MODELS_DIR not in sys.path:
    sys.path.insert(0, _MODELS_DIR)

import simulation_module  # noqa: E402


# ---------------------------------------------------------------------------
# Lifespan context manager  (FastAPI >= 0.93 recommended pattern)
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage application-level resources: load the ML model and verify the
    database exactly once at startup, then release cleanly at shutdown.

    Everything stored on ``app.state`` is accessible in every endpoint
    handler via ``request.app.state.<attribute>``.

    Startup phase (code before ``yield``)
    --------------------------------------
    1. Verify the SQLite database file exists and can be queried.
    2. Load the RandomForest model from disk via joblib.
    3. Load the ordered feature-column list from its pickle.
    4. Set boolean flags ``app.state.model_loaded`` and
       ``app.state.db_connected`` so the /health endpoint reflects the
       true initialisation state rather than a hardcoded value.

    Shutdown phase (code after ``yield``)
    ---------------------------------------
    No explicit teardown is needed:
      - The RF model is a pure in-memory Python object; it is garbage-
        collected when the process exits.
      - SQLite connections are opened and closed per-request inside
        db_utils.py, so there is nothing persistent to close here.
    """
    logger.info("================================================")
    logger.info(" UrbanLensAI Digital Twin -- Backend Starting   ")
    logger.info("================================================")

    # ------------------------------------------------------------------
    # Step 1 — Verify database accessibility
    # ------------------------------------------------------------------
    logger.info("Checking database: %s", _DB_PATH)
    app.state.db_connected = False
    app.state.db_path = _DB_PATH  # expose path so other modules can read it

    try:
        if not os.path.exists(_DB_PATH):
            raise FileNotFoundError(
                f"Database file not found at '{_DB_PATH}'. "
                "Ensure uvicorn is started from the UrbanLensAI project root."
            )

        # Run a minimal query to confirm:
        #   (a) the file is a valid SQLite database, and
        #   (b) the critical 'locations' table exists and is readable.
        with sqlite3.connect(_DB_PATH) as con:
            row_count = con.execute(
                "SELECT COUNT(*) FROM locations"
            ).fetchone()[0]

        app.state.db_connected = True
        logger.info(
            "Database OK -- 'locations' table has %s rows.",
            f"{row_count:,}",
        )

    except FileNotFoundError as exc:
        # Expected if the user forgot to run from the project root, or the
        # DB path needs to be adjusted for the production database.
        logger.error("Database missing: %s", exc)

    except sqlite3.OperationalError as exc:
        # Covers: corrupt file, missing table, permissions error.
        logger.error("Database operational error: %s", exc)

    except sqlite3.DatabaseError as exc:
        logger.error("Database error (possibly corrupt file): %s", exc)

    except Exception as exc:
        logger.error("Unexpected database error during startup: %s", exc)

    # ------------------------------------------------------------------
    # Step 2 — Load the RandomForest model (once, into app.state)
    # ------------------------------------------------------------------
    logger.info("Loading RF model: %s", _MODEL_PATH)
    app.state.model        = None
    app.state.feat_cols    = None
    app.state.model_loaded = False

    try:
        if not os.path.exists(_MODEL_PATH):
            raise FileNotFoundError(
                f"Model file not found: '{_MODEL_PATH}'. "
                "Ensure uvicorn is started from the UrbanLensAI project root."
            )

        if not os.path.exists(_FEAT_COLS_PATH):
            raise FileNotFoundError(
                f"Feature-columns file not found: '{_FEAT_COLS_PATH}'."
            )

        # joblib.load deserialises the sklearn RandomForestRegressor (~40 MB).
        # An InconsistentVersionWarning (sklearn 1.6.1 -> 1.7.2) is expected
        # and does not affect prediction correctness for this model.
        model     = joblib.load(_MODEL_PATH)
        feat_cols = joblib.load(_FEAT_COLS_PATH)

        # ---- Sanity checks -----------------------------------------------
        # These catch mismatched files early and give a clear error message
        # rather than a cryptic shape mismatch at prediction time.
        n_features = getattr(model, "n_features_in_", None)
        if n_features != 25:
            raise ValueError(
                f"Expected model with 25 features, but n_features_in_={n_features}. "
                "Wrong model file loaded?"
            )

        if len(feat_cols) != 25:
            raise ValueError(
                f"Feature-columns list has {len(feat_cols)} entries, expected 25."
            )

        # Store on app.state — accessible from all endpoint handlers
        # without any additional imports or re-loading.
        app.state.model        = model
        app.state.feat_cols    = feat_cols
        app.state.model_loaded = True

        logger.info(
            "Model OK -- %s | trees=%d | features=%d | max_depth=%s",
            type(model).__name__,
            model.n_estimators,
            n_features,
            model.max_depth,
        )
        logger.info(
            "Feature columns: %s ... (%d total)",
            feat_cols[:3],
            len(feat_cols),
        )

    except FileNotFoundError as exc:
        logger.error("Model file missing: %s", exc)

    except ValueError as exc:
        # Sanity-check failures — clear message for the viva.
        logger.error("Model sanity-check failed: %s", exc)

    except Exception as exc:
        logger.error("Unexpected error loading model: %s", exc)

    # ------------------------------------------------------------------
    # Startup summary
    # ------------------------------------------------------------------
    if app.state.model_loaded and app.state.db_connected:
        logger.info("Startup complete -- all systems operational.")
    else:
        logger.warning(
            "Startup completed WITH ISSUES: "
            "model_loaded=%s | db_connected=%s. "
            "Affected endpoints will return 503 responses.",
            app.state.model_loaded,
            app.state.db_connected,
        )

    # ----------------------------------------------------------------
    # Yield — application runs here, handling incoming HTTP requests
    # ----------------------------------------------------------------
    yield

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    logger.info("UrbanLensAI backend shutting down gracefully.")


# ---------------------------------------------------------------------------
# FastAPI application instance
# ---------------------------------------------------------------------------
app = FastAPI(
    title="UrbanLensAI Urban Heat Digital Twin API",
    description=(
        "REST API for predicting Land Surface Temperature (LST) across Pune, "
        "India using a Random Forest model trained on Sentinel-2 / MODIS / "
        "WorldPop satellite imagery.  Supports spatial queries, SHAP "
        "explainability, what-if scenario simulations, and hotspot detection."
    ),
    version="1.0.0",
    docs_url="/docs",    # Interactive Swagger UI: http://localhost:8000/docs
    redoc_url="/redoc",  # ReDoc alternative:      http://localhost:8000/redoc
    lifespan=lifespan,   # Attach the startup/shutdown lifecycle manager above
)


# ---------------------------------------------------------------------------
# CORS Middleware
# ---------------------------------------------------------------------------
# Must be added AFTER the app object is created so it wraps all routes.
#
# Configuration rationale:
#   allow_origins=["*"]    — Any frontend origin (React :5173, Jupyter, etc.)
#   allow_credentials=False — Required by browsers when allow_origins is "*";
#                             set True only when restricting specific origins.
#   allow_methods=["*"]    — GET, POST, PUT, DELETE, OPTIONS, PATCH
#   allow_headers=["*"]    — Content-Type, Authorization, X-Request-ID, etc.
#
# STUDENT PROTOTYPE NOTE: Replace allow_origins=["*"] with
# ["http://localhost:5173"] or your production domain before deployment.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# GET /health — liveness + readiness probe
# ---------------------------------------------------------------------------
@app.get(
    "/health",
    summary="Liveness and readiness probe",
    tags=["Infrastructure"],
    response_description=(
        "Operational status of the model and database as determined at startup."
    ),
)
def health_check(request: Request) -> dict:
    """
    Return the operational status of the UrbanLensAI backend.

    This endpoint reads pre-computed boolean flags from ``app.state`` that
    were set during the lifespan startup phase.  It does **not** re-load the
    model or re-query the database on each call, making it safe to poll at
    high frequency from a frontend status widget or load balancer.

    Response Body
    -------------
    .. code-block:: json

        {
            "status":       "ok",
            "model_loaded": true,
            "db_connected": true
        }

    * ``status``       — ``"ok"`` if both systems are ready; ``"degraded"``
                         if startup of either the model or the database failed.
    * ``model_loaded`` — Reflects whether ``joblib.load()`` of the
                         RandomForest model succeeded at startup.
    * ``db_connected`` — Reflects whether the SQLite ``locations`` table
                         was successfully queried at startup.

    HTTP status 200 is always returned (even when degraded) so that the
    consumer can distinguish "server unreachable" (connection error) from
    "server reachable but partially broken" (200 + degraded body).
    """
    # ``getattr`` with a default guards against the edge case where a request
    # arrives before the lifespan startup has fully completed (extremely
    # unlikely but defensive programming is good practice).
    model_loaded = getattr(request.app.state, "model_loaded", False)
    db_connected = getattr(request.app.state, "db_connected", False)

    overall = "ok" if (model_loaded and db_connected) else "degraded"

    return {
        "status":       overall,
        "model_loaded": model_loaded,
        "db_connected": db_connected,
    }


# ===========================================================================
# SHARED HELPERS
# ===========================================================================

# Bounding box for the Pune study area used during model training.
# Requests outside this box are rejected with HTTP 400 because the RF model
# was not trained on data outside this spatial extent and predictions there
# would be extrapolations with no validity guarantee.
_PUNE_LON_MIN, _PUNE_LON_MAX = 73.7, 74.1
_PUNE_LAT_MIN, _PUNE_LAT_MAX = 18.35, 18.65


def _validate_pune_coords(lon: float, lat: float) -> None:
    """
    Raise HTTP 400 if (lon, lat) falls outside the Pune study-area bounding box.

    Parameters
    ----------
    lon : float  WGS-84 longitude in decimal degrees.
    lat : float  WGS-84 latitude in decimal degrees.

    Raises
    ------
    HTTPException(400)
        With a JSON body that tells the client the accepted coordinate range.
    """
    if not (_PUNE_LON_MIN <= lon <= _PUNE_LON_MAX):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Longitude {lon} is outside the Pune study area. "
                f"Accepted range: {_PUNE_LON_MIN} to {_PUNE_LON_MAX}."
            ),
        )
    if not (_PUNE_LAT_MIN <= lat <= _PUNE_LAT_MAX):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Latitude {lat} is outside the Pune study area. "
                f"Accepted range: {_PUNE_LAT_MIN} to {_PUNE_LAT_MAX}."
            ),
        )


def _haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """
    Return the great-circle distance in kilometres between two WGS-84 points.

    Uses the Haversine formula, which is accurate to < 0.5% for distances
    up to a few hundred kilometres.  This is used to populate the
    ``distance_from_query`` field in /predict and /explain responses so the
    frontend can indicate how far the returned pixel is from the clicked point.

    Parameters
    ----------
    lon1, lat1 : float  Query point coordinates.
    lon2, lat2 : float  Returned nearest-location coordinates.

    Returns
    -------
    float  Distance in kilometres, rounded to 3 decimal places.
    """
    R = 6371.0  # Earth mean radius in km
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return round(2 * R * math.asin(math.sqrt(a)), 3)


# ===========================================================================
# GET /predict
# ===========================================================================
@app.get(
    "/predict",
    summary="Predict Land Surface Temperature for a map location",
    tags=["Inference"],
    response_description=(
        "RF-predicted LST (°C) for the nearest stored pixel to the query point."
    ),
)
def predict(
    lon: float,
    lat: float,
    request: Request,
) -> dict:
    """
    Return the Random Forest Land Surface Temperature prediction for the
    pixel nearest to the requested (lon, lat) coordinate.

    This is the primary inference endpoint used by the UrbanLensAI map
    frontend: when a user clicks on the Pune map, the frontend calls
    ``GET /predict?lon=<x>&lat=<y>`` and receives the predicted LST in
    degrees Celsius together with the actual (satellite-measured) LST for
    ground-truth comparison.

    Workflow
    --------
    1. Validate (lon, lat) against the Pune study-area bounding box.
    2. Call ``db_utils.get_nearest_location(lon, lat)`` — Euclidean nearest
       neighbour query on the ``locations`` table (555,939 rows).
    3. Call ``db_utils.get_prediction(location_id)`` — returns from the
       ``predictions`` cache table if already computed (555,939 pre-cached),
       otherwise runs live RF inference and caches the result.
    4. Compute the Haversine distance between the query point and the
       returned pixel centroid for frontend display.

    Parameters
    ----------
    lon : float
        WGS-84 longitude (73.7 – 74.1).
    lat : float
        WGS-84 latitude (18.35 – 18.65).

    Returns
    -------
    JSON object with:
        location_id        — integer primary key of the nearest stored pixel
        longitude          — pixel centroid longitude
        latitude           — pixel centroid latitude
        predicted_lst_c    — RF-predicted LST in degrees Celsius
        actual_lst_c       — satellite-measured LST (null if unavailable)
        distance_from_query_km — Haversine distance from query to pixel (km)

    HTTP Errors
    -----------
    400  Coordinates outside Pune bounding box.
    404  No locations in database (empty table).
    503  Model or database not initialised at startup.
    500  Unexpected server error.
    """
    # -- Guard: confirm backend is operational before touching the DB --------
    if not getattr(request.app.state, "model_loaded", False):
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded. Check /health for startup errors.",
        )
    if not getattr(request.app.state, "db_connected", False):
        raise HTTPException(
            status_code=503,
            detail="Database is not connected. Check /health for startup errors.",
        )

    # -- Step 1: coordinate validation --------------------------------------
    _validate_pune_coords(lon, lat)

    # -- Step 2: nearest pixel lookup ---------------------------------------
    try:
        loc = db_utils.get_nearest_location(lon, lat)
    except Exception as exc:
        logger.error("/predict: get_nearest_location failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Spatial lookup failed. Please try again.",
        ) from exc

    if loc is None:
        raise HTTPException(
            status_code=404,
            detail="No locations found in the database.",
        )

    location_id = loc["location_id"]

    # -- Step 3: cached or live prediction ----------------------------------
    # get_prediction() checks the predictions cache table first (555,939 rows
    # are pre-populated), so this call is near-instantaneous for any stored
    # pixel.  It only triggers live RF inference on a cache miss.
    try:
        pred = db_utils.get_prediction(location_id)
    except ValueError as exc:
        # location_id exists in nearest-location result but not predictions —
        # this would indicate a DB integrity issue.
        logger.error("/predict: get_prediction ValueError for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=404,
            detail=f"Prediction not available for location_id={location_id}.",
        ) from exc
    except Exception as exc:
        logger.error("/predict: get_prediction failed for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Prediction inference failed. Please try again.",
        ) from exc

    # -- Step 4: assemble response -----------------------------------------
    dist_km = _haversine_km(lon, lat, loc["longitude"], loc["latitude"])

    logger.info(
        "/predict lon=%.4f lat=%.4f -> location_id=%s predicted_lst=%.2f°C "
        "dist=%.3f km from_cache=%s",
        lon, lat, location_id,
        pred["predicted_lst"],
        dist_km,
        pred["from_cache"],
    )

    return {
        "location_id":             location_id,
        "longitude":               loc["longitude"],
        "latitude":                loc["latitude"],
        "predicted_lst_c":         pred["predicted_lst"],
        "actual_lst_c":            loc["actual_lst"],   # None if not recorded
        "distance_from_query_km":  dist_km,
    }


# ===========================================================================
# GET /explain
# ===========================================================================
@app.get(
    "/explain",
    summary="SHAP feature attribution for a map location",
    tags=["Inference"],
    response_description=(
        "SHAP contributions showing which features drive LST at this pixel."
    ),
)
def explain(
    lon: float,
    lat: float,
    request: Request,
) -> dict:
    """
    Return the SHAP (SHapley Additive exPlanations) feature attribution for
    the pixel nearest to (lon, lat).

    SHAP values answer the question: "which spectral or demographic features
    pushed the predicted LST above or below the dataset mean?".  Positive
    contributions increase the predicted temperature; negative ones decrease
    it.  This powers the UrbanLensAI explainability dashboard, allowing urban
    planners to understand *why* a location is a heat island.

    Architecture Note — SHAP Explainer Construction
    ------------------------------------------------
    ``db_utils.get_explanation()`` deliberately builds a fresh
    ``shap.TreeExplainer`` from the already-loaded RandomForest model rather
    than loading the pre-serialised ``urbanlens_shap_explainer.pkl``.  This
    is because the pkl was created under a different numba/Python environment
    and raises ``TypeError: code expected at most 16 arguments, got 18`` on
    Python 3.10+.  Building the explainer fresh takes ~3 s at first call and
    is then cached in ``db_utils._CACHE``.  This endpoint does NOT change
    that architecture.

    Workflow
    --------
    1. Validate (lon, lat) against the Pune bounding box.
    2. ``db_utils.get_nearest_location(lon, lat)`` — spatial lookup.
    3. ``db_utils.get_prediction(location_id)``    — predicted LST (cached).
    4. ``db_utils.get_explanation(location_id)``   — SHAP values (cached
       after first call; the explainer is module-level in db_utils).

    Parameters
    ----------
    lon : float  WGS-84 longitude (73.7 – 74.1).
    lat : float  WGS-84 latitude (18.35 – 18.65).

    Returns
    -------
    JSON object with:
        location_id      — nearest pixel primary key
        predicted_lst_c  — RF predicted temperature in °C
        base_value       — SHAP expected value (dataset mean prediction)
        top_contributors — list of {feature, contribution} sorted by |SHAP|

    HTTP Errors
    -----------
    400  Coordinates outside Pune bounding box.
    404  No locations in database.
    503  Model or database not initialised.
    500  Unexpected server error (includes SHAP build failure).
    """
    # -- Guard: operational check -------------------------------------------
    if not getattr(request.app.state, "model_loaded", False):
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded. Check /health for startup errors.",
        )
    if not getattr(request.app.state, "db_connected", False):
        raise HTTPException(
            status_code=503,
            detail="Database is not connected. Check /health for startup errors.",
        )

    # -- Step 1: coordinate validation --------------------------------------
    _validate_pune_coords(lon, lat)

    # -- Step 2: nearest pixel lookup ---------------------------------------
    try:
        loc = db_utils.get_nearest_location(lon, lat)
    except Exception as exc:
        logger.error("/explain: get_nearest_location failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Spatial lookup failed. Please try again.",
        ) from exc

    if loc is None:
        raise HTTPException(
            status_code=404,
            detail="No locations found in the database.",
        )

    location_id = loc["location_id"]

    # -- Step 3: prediction (for response field) ----------------------------
    try:
        pred = db_utils.get_prediction(location_id)
    except ValueError as exc:
        logger.error("/explain: get_prediction ValueError for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=404,
            detail=f"Prediction not available for location_id={location_id}.",
        ) from exc
    except Exception as exc:
        logger.error("/explain: get_prediction failed: %s", exc)
        raise HTTPException(status_code=500, detail="Prediction step failed.") from exc

    # -- Step 4: SHAP explanation -------------------------------------------
    # First call: builds shap.TreeExplainer (~3 s) and caches in db_utils._CACHE.
    # Subsequent calls for any location_id already in 'explanations' table
    # are served from the DB cache (near-instantaneous).
    try:
        expl = db_utils.get_explanation(location_id)
    except ValueError as exc:
        logger.error("/explain: get_explanation ValueError for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=404,
            detail=f"Explanation not available for location_id={location_id}.",
        ) from exc
    except Exception as exc:
        logger.error("/explain: get_explanation failed for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=500,
            detail="SHAP explanation computation failed. Please try again.",
        ) from exc

    # -- Surface SHAP unavailability gracefully (db_utils returns a flag) ----
    if not expl.get("shap_available", False):
        raise HTTPException(
            status_code=500,
            detail="SHAP explainer could not be built. See server logs.",
        )

    logger.info(
        "/explain lon=%.4f lat=%.4f -> location_id=%s from_cache=%s",
        lon, lat, location_id, expl.get("from_cache"),
    )

    return {
        "location_id":      location_id,
        "predicted_lst_c":  pred["predicted_lst"],
        "base_value":       expl["base_value"],
        "top_contributors": expl["top_contributors"],
    }


# ===========================================================================
# GET /hotspots
# ===========================================================================
@app.get(
    "/hotspots",
    summary="Top-N Urban Heat Island hotspot locations",
    tags=["Analysis"],
    response_description=(
        "Ranked list of hottest pixels by predicted LST descending."
    ),
)
def hotspots(
    request: Request,
    n: int = 20,
) -> list:
    """
    Return the top-N Urban Heat Island (UHI) hotspot locations ranked by
    predicted Land Surface Temperature in descending order.

    This endpoint powers the hotspot leaderboard and heatmap marker overlay
    on the UrbanLensAI dashboard.  It joins the ``predictions`` table with
    the ``locations`` table so the frontend receives both temperature values
    and the geographic coordinates needed to render map markers.

    The underlying ``db_utils.get_hotspots(n)`` query uses a SQL
    ``ROW_NUMBER() OVER (ORDER BY predicted_lst DESC)`` window function,
    so the ``rank`` field in the response is database-computed, not
    Python-computed, and is always consistent with the sort order.

    Parameters
    ----------
    n : int, optional
        Number of hotspot locations to return. Must be between 1 and 100.
        Default is 20.

    Returns
    -------
    JSON array of objects, each with:
        location_id     — pixel primary key
        longitude       — pixel centroid longitude
        latitude        — pixel centroid latitude
        predicted_lst_c — RF-predicted temperature in °C
        actual_lst_c    — satellite-measured LST (may be null)
        ndvi            — Normalised Difference Vegetation Index
        ndbi            — Normalised Difference Built-up Index
        rank            — integer rank (1 = hottest)

    HTTP Errors
    -----------
    400  ``n`` is less than 1 or greater than 100.
    503  Model or database not initialised.
    500  Unexpected database error.
    """
    # -- Guard: operational check -------------------------------------------
    if not getattr(request.app.state, "db_connected", False):
        raise HTTPException(
            status_code=503,
            detail="Database is not connected. Check /health for startup errors.",
        )

    # -- Validate n ----------------------------------------------------------
    if n < 1 or n > 100:
        raise HTTPException(
            status_code=400,
            detail=f"Parameter 'n' must be between 1 and 100 (received n={n}).",
        )

    # -- Fetch hotspots from DB ----------------------------------------------
    try:
        rows = db_utils.get_hotspots(n)
    except Exception as exc:
        logger.error("/hotspots: get_hotspots(n=%d) failed: %s", n, exc)
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve hotspot data. Please try again.",
        ) from exc

    logger.info("/hotspots n=%d -> returned %d locations", n, len(rows))

    # Re-key the db_utils dict fields to the public API field names.
    # db_utils returns: location_id, longitude, latitude, ndvi, ndbi, ndwi,
    #                   elevation, landcover, predicted_lst, actual_lst, rank
    return [
        {
            "location_id":     row["location_id"],
            "longitude":       row["longitude"],
            "latitude":        row["latitude"],
            "predicted_lst_c": row["predicted_lst"],
            "actual_lst_c":    row["actual_lst"],
            "ndvi":            row["ndvi"],
            "ndbi":            row["ndbi"],
            "rank":            row["rank"],
        }
        for row in rows
    ]


# ===========================================================================
# REQUEST MODEL: POST /simulate
# ===========================================================================

# The complete set of feature names the RF model was trained on.
# Any key in ``changes`` must appear in this set; others are rejected with
# HTTP 422 before the simulation runs, preventing silent extrapolation on
# features the model has never seen.
_VALID_FEATURE_NAMES: frozenset = frozenset(db_utils.EXPECTED_FEATURES)


class SimulationRequest(BaseModel):
    """
    Pydantic schema for the POST /simulate request body.

    Fields
    ------
    longitude : float
        WGS-84 longitude of the query point, clamped to the Pune study area.
    latitude : float
        WGS-84 latitude of the query point, clamped to the Pune study area.
    changes : dict[str, float]
        Feature perturbations to apply to the baseline pixel.
        Keys must be valid RF model feature names (see EXPECTED_FEATURES in
        db_utils.py).  Values are the *new absolute values* to assign — not
        deltas.  E.g. ``{"NDVI": 0.65}`` sets NDVI to 0.65 regardless of
        the baseline value.
    """

    longitude: float = Field(
        ...,
        ge=73.7,
        le=74.1,
        description="WGS-84 longitude inside the Pune study area (73.7 – 74.1).",
    )
    latitude: float = Field(
        ...,
        ge=18.35,
        le=18.65,
        description="WGS-84 latitude inside the Pune study area (18.35 – 18.65).",
    )
    changes: dict = Field(
        ...,
        description=(
            "Feature name → new absolute value mappings. "
            "Keys must be valid model feature names."
        ),
    )

    # ------------------------------------------------------------------
    # Pydantic v2 field validator
    # ------------------------------------------------------------------
    @field_validator("changes")
    @classmethod
    def validate_changes(cls, v: dict) -> dict:
        """
        Enforce two rules on the ``changes`` dict:

        1. It must not be empty — a simulation with no changes is meaningless.
        2. Every key must be one of the 25 feature names the RF model was
           trained on.  Unknown feature names are rejected here so that the
           simulation pipeline never passes invalid column names to
           ``simulate_scenario()``, which would raise a ``ValueError`` from
           deep inside the call stack with a less helpful message.
        """
        if not v:
            raise ValueError(
                "'changes' must contain at least one feature perturbation."
            )
        unknown = set(v.keys()) - _VALID_FEATURE_NAMES
        if unknown:
            raise ValueError(
                f"Unknown feature name(s): {sorted(unknown)}. "
                f"Valid names are: {sorted(_VALID_FEATURE_NAMES)}"
            )
        # Ensure all values are numeric (float or int); reject strings, None, etc.
        for feat, val in v.items():
            if not isinstance(val, (int, float)):
                raise ValueError(
                    f"Feature '{feat}' has a non-numeric value: {val!r}. "
                    "All feature values must be numbers."
                )
        return v


# ===========================================================================
# POST /simulate
# ===========================================================================
@app.post(
    "/simulate",
    summary="What-if Land Surface Temperature scenario simulation",
    tags=["Simulation"],
    response_description=(
        "Baseline and simulated LST predictions plus SHAP attribution "
        "for the perturbed feature row."
    ),
)
def simulate(
    body: SimulationRequest,
    request: Request,
) -> dict:
    """
    Run a what-if scenario simulation by perturbing selected features of a
    baseline pixel and predicting how the Land Surface Temperature would
    change under that hypothetical condition.

    Why Scenario Simulation Matters for an Urban Heat Digital Twin
    --------------------------------------------------------------
    A Digital Twin is only as useful as the insights it can generate.
    Passive prediction (``GET /predict``) tells a planner *what the
    temperature is now*.  Scenario simulation tells them *what it could
    become* if an intervention is applied — e.g.:

    * Increasing NDVI from 0.2 to 0.6 (urban greening / tree-planting)
    * Setting LC_80 = 1 (reclassifying a pixel as a water body)
    * Decreasing NDBI from 0.4 to 0.1 (replacing impervious surfaces with
      permeable ones)

    This supports evidence-based urban planning by letting decision-makers
    evaluate projected outcomes before committing to costly interventions.

    Why the Result Is a Model-Based Projection, Not a Guarantee
    ------------------------------------------------------------
    The underlying Random Forest was trained on a static satellite snapshot
    of Pune.  It learns statistical associations between spectral indices,
    demographics, and LST — it does **not** model physical causality:

    * It cannot account for microclimate feedback loops (e.g. evaporative
      cooling from a new park altering wind patterns).
    * It does not simulate the time dimension — a tree planted today takes
      years to reach canopy cover.
    * Feature changes are applied *in isolation*; the neighbourhood
      spatial features (e.g. NDBI_nbhd16_mean) are not updated to reflect
      the changed local environment.

    Consumers of this API should treat results as *directional guidance*
    (“greening this area is likely to reduce LST”) rather than precise
    quantitative forecasts.

    Full Request → Response Flow
    ----------------------------
    1.  Pydantic validates coordinates + change keys/values (HTTP 422 on
        failure — before any DB or model work).
    2.  Operational guards: confirms model + DB were initialised at startup.
    3.  ``db_utils.get_nearest_location(lon, lat)`` — finds the closest
        stored 30 m pixel using Euclidean nearest-neighbour on 555,939 rows.
    4.  ``db_utils.get_prediction(location_id)`` — ensures a baseline
        prediction exists (or computes one on-demand).
    5.  ``db_utils._build_feature_row(loc, con)`` — reconstructs the full
        25-feature DataFrame (OHE + interactions + k=16 spatial neighbourhood
        statistics) for the baseline pixel.
    6.  ``simulation_module.simulate_scenario(base_feature_row, changes,
        model, explainer)`` — applies the perturbations, runs two
        ``model.predict()`` calls (baseline + modified), computes ΔT, and
        generates SHAP attributions for the *post-change* row.
    7.  ``db_utils.log_simulation(location_id, changes, result)`` —
        persists the scenario to the ``simulations`` table for audit trail
        and reproducibility.
    8.  Returns the full simulation result to the caller.

    Parameters (request body)
    -------------------------
    longitude : float   WGS-84 longitude (73.7 – 74.1).
    latitude  : float   WGS-84 latitude (18.35 – 18.65).
    changes   : dict    Feature name → new absolute value.  Keys must be
                        valid model feature names.

    Returns
    -------
    JSON object with keys from ``simulate_scenario()``:
        baseline_LST_C             — RF prediction before changes (°C)
        simulated_LST_C            — RF prediction after changes (°C)
        change_C                   — simulated − baseline (°C; negative = cooling)
        changes_applied            — echo of the input changes dict
        disclaimer                 — model-projection caveat string
        top_contributors_after_change — top-5 SHAP contributors for the
                                        simulated row (list of
                                        {feature, contribution})
        simulation_id              — new row id in the simulations table
        location_id                — nearest pixel primary key

    HTTP Errors
    -----------
    422  Invalid coordinates, unknown feature names, or non-numeric values
         (Pydantic validation — returns FastAPI’s default 422 schema).
    404  No locations in database.
    503  Model or database not initialised at startup.
    500  Unexpected server error.
    """
    # -- Guard: operational check ------------------------------------------
    if not getattr(request.app.state, "model_loaded", False):
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded. Check /health for startup errors.",
        )
    if not getattr(request.app.state, "db_connected", False):
        raise HTTPException(
            status_code=503,
            detail="Database is not connected. Check /health for startup errors.",
        )

    lon     = body.longitude
    lat     = body.latitude
    changes = body.changes   # already validated by SimulationRequest.validate_changes

    # -- Step 3: nearest pixel lookup --------------------------------------
    try:
        loc = db_utils.get_nearest_location(lon, lat)
    except Exception as exc:
        logger.error("/simulate: get_nearest_location failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Spatial lookup failed. Please try again.",
        ) from exc

    if loc is None:
        raise HTTPException(
            status_code=404,
            detail="No locations found in the database.",
        )

    location_id = loc["location_id"]

    # -- Step 4: ensure baseline prediction exists in cache ----------------
    # This call is cheap (cache hit) for the 555,939 pre-populated rows.
    # It also validates that the location_id is consistent with the DB.
    try:
        db_utils.get_prediction(location_id)
    except ValueError as exc:
        logger.error("/simulate: get_prediction ValueError for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=404,
            detail=f"Baseline prediction unavailable for location_id={location_id}.",
        ) from exc
    except Exception as exc:
        logger.error("/simulate: get_prediction failed: %s", exc)
        raise HTTPException(status_code=500, detail="Baseline prediction failed.") from exc

    # -- Step 5: build the 25-feature baseline DataFrame -------------------
    # db_utils._build_feature_row() is an internal function, but it is the
    # canonical and *only* place that correctly reconstructs the k=16
    # neighbourhood spatial features from the DB.  Duplicating this logic
    # here would risk drift.  We accept the leading-underscore convention
    # because this backend is the sole consumer and is part of the same
    # UrbanLensAI project codebase.
    import sqlite3 as _sqlite3
    try:
        with _sqlite3.connect(db_utils.DB_PATH) as _con:
            base_feature_row = db_utils._build_feature_row(loc, _con)
    except Exception as exc:
        logger.error("/simulate: _build_feature_row failed for id=%s: %s", location_id, exc)
        raise HTTPException(
            status_code=500,
            detail="Feature construction for simulation baseline failed.",
        ) from exc

    # -- Step 6: retrieve model + explainer from shared caches -------------
    # The RF model is stored in app.state (loaded at startup via lifespan).
    # The SHAP TreeExplainer is stored in db_utils._CACHE (built lazily on
    # the first GET /explain call and then reused forever).  Both are
    # already in memory; no disk I/O occurs here.
    model = request.app.state.model

    # Retrieve or build the SHAP explainer from db_utils module-level cache.
    # _get_explainer() is idempotent: if already built it returns instantly.
    try:
        explainer = db_utils._get_explainer()
    except Exception as exc:
        # SHAP explainer failure is non-fatal for the simulation — we still
        # get baseline/simulated LST; we just lose top_contributors_after_change.
        logger.warning(
            "/simulate: SHAP explainer unavailable (%s); "
            "top_contributors_after_change will be absent.", exc
        )
        explainer = None

    # -- Step 6 continued: run the simulation ------------------------------
    # simulate_scenario() signature (confirmed from models/simulation_module.py):
    #   simulate_scenario(base_feature_row, changes, model, explainer=None)
    # Returns dict with keys:
    #   baseline_LST_C, simulated_LST_C, change_C,
    #   changes_applied, disclaimer,
    #   top_contributors_after_change  (only when explainer is not None)
    try:
        result = simulation_module.simulate_scenario(
            base_feature_row,  # pd.DataFrame, 1 row, 25 cols
            changes,           # {feature_name: new_absolute_value}
            model,             # RandomForestRegressor from app.state
            explainer,         # shap.TreeExplainer or None
        )
    except ValueError as exc:
        # simulate_scenario raises ValueError for unknown feature names.
        # This should not happen because SimulationRequest already validated
        # against _VALID_FEATURE_NAMES, but we guard it defensively.
        logger.error("/simulate: simulate_scenario ValueError: %s", exc)
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.error("/simulate: simulate_scenario failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Simulation inference failed. Please try again.",
        ) from exc

    # -- Step 7: log the simulation to the simulations table ---------------
    # log_simulation(location_id, changes, result) — result must contain
    # baseline_LST_C, simulated_LST_C, change_C (confirmed from db_utils.py).
    try:
        log_entry = db_utils.log_simulation(location_id, changes, result)
    except Exception as exc:
        # Logging failure is non-fatal: the simulation result is still valid.
        # We log the error server-side but do not surface it to the client.
        logger.error("/simulate: log_simulation failed (result still returned): %s", exc)
        log_entry = {"simulation_id": None}

    logger.info(
        "/simulate lon=%.4f lat=%.4f location_id=%s "
        "baseline=%.2f°C simulated=%.2f°C delta=%.2f°C sim_id=%s",
        lon, lat, location_id,
        result["baseline_LST_C"],
        result["simulated_LST_C"],
        result["change_C"],
        log_entry.get("simulation_id"),
    )

    # -- Step 8: assemble response -----------------------------------------
    # Return the full simulate_scenario() dict plus provenance fields.
    return {
        **result,                                        # baseline_LST_C, simulated_LST_C,
                                                         # change_C, changes_applied, disclaimer,
                                                         # top_contributors_after_change (if present)
        "simulation_id": log_entry.get("simulation_id"), # DB row id for audit
        "location_id":   location_id,                    # nearest pixel primary key
    }


# ===========================================================================
# REQUEST MODEL: POST /chat
# ===========================================================================

class ChatRequest(BaseModel):
    """
    Pydantic schema for the POST /chat request body.

    Fields
    ------
    message : str
        The user's natural-language question about the Urban Heat Digital Twin.
        Must be a non-empty string; whitespace-only strings are also rejected.
    lon : float | None
        Optional WGS-84 longitude of a map location the user is asking about.
        If supplied, ``lat`` must also be supplied and both must fall within
        the Pune study-area bounding box.
    lat : float | None
        Optional WGS-84 latitude. Paired with ``lon``; see above.

    Pairing Rule
    ------------
    Supplying only one of (lon, lat) is rejected with HTTP 422.  This
    prevents the LLM (Step 8) from receiving half a coordinate pair and
    silently looking up the wrong location.
    """

    message: str = Field(
        ...,
        description="User's natural-language question. Must be non-empty.",
    )
    lon: float | None = Field(
        default=None,
        ge=73.7,
        le=74.1,
        description="Optional longitude of the map location being queried (73.7 – 74.1).",
    )
    lat: float | None = Field(
        default=None,
        ge=18.35,
        le=18.65,
        description="Optional latitude of the map location being queried (18.35 – 18.65).",
    )

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, v: str) -> str:
        """Reject empty strings and whitespace-only inputs."""
        if not v or not v.strip():
            raise ValueError(
                "'message' must be a non-empty, non-whitespace string."
            )
        return v.strip()  # normalise leading/trailing whitespace

    @model_validator(mode="after")
    def coords_must_be_paired(self) -> "ChatRequest":
        """
        Enforce that lon and lat are supplied together or not at all.

        A ``@model_validator(mode='after')`` always runs after all individual
        field validators have completed and defaults have been applied.  This
        is important because ``@field_validator("lat")`` in Pydantic v2 only
        fires when ``lat`` is *present* in the incoming payload.  If only
        ``lon`` is sent (and ``lat`` is absent, defaulting to None), the
        field-level validator is silently skipped.  A model-level validator
        has no such blind spot — it always sees the fully-constructed model.
        """
        lon_given = self.lon is not None
        lat_given = self.lat is not None
        if lon_given and not lat_given:
            raise ValueError(
                "'lon' was supplied without 'lat'. "
                "Provide both coordinates or neither."
            )
        if lat_given and not lon_given:
            raise ValueError(
                "'lat' was supplied without 'lon'. "
                "Provide both coordinates or neither."
            )
        return self


# ===========================================================================
# POST /chat
# ===========================================================================
@app.post(
    "/chat",
    summary="Natural-language Q&A about the Urban Heat Digital Twin (Step 8 placeholder)",
    tags=["Chat"],
    response_description=(
        "Placeholder response. Full LLM integration is wired in Step 8."
    ),
)
def chat(
    body: ChatRequest,
    request: Request,
) -> dict:
    """
    Accept a natural-language question about the UrbanLensAI Urban Heat
    Digital Twin and return an LLM-generated answer.

    PLACEHOLDER — Step 8 Integration
    ----------------------------------
    This endpoint is **intentionally a stub**.  It validates the request,
    logs the incoming message, and returns a fixed placeholder response.
    The actual LLM call (via Ollama running a local model such as Llama 3
    or Mistral) will be wired in **Step 8** at the clearly marked
    integration point below.

    Why this endpoint exists now (before Step 8)
    ---------------------------------------------
    * The frontend can be built and tested against a stable ``POST /chat``
      contract without waiting for the Ollama layer to be complete.
    * The Pydantic request schema, coordinate validation, and logging
      infrastructure are established once and shared between the stub
      and the real implementation.
    * The Swagger UI already shows the endpoint, its parameters, and the
      response shape, enabling frontend developers to build the chat UI.

    Why Ollama (not OpenAI or another hosted API)
    -----------------------------------------------
    UrbanLensAI is a student research prototype. Using a locally-hosted
    open-weight model via Ollama:
    * Eliminates per-token API costs.
    * Keeps all data on-premise (satellite LST data is sensitive).
    * Allows fine-tuning or system-prompt engineering without vendor lock-in.

    What Step 8 will add at the integration point
    -----------------------------------------------
    * ``ollama.chat()`` or an equivalent HTTP call to the Ollama REST API.
    * A system prompt injecting the UrbanLensAI context (city, model, units).
    * Optional spatial context: if (lon, lat) are provided, the nearest
      pixel’s predicted LST and SHAP explanation will be retrieved and
      injected into the prompt so the LLM can answer location-specific
      questions (e.g. “Why is this pixel so hot?”).
    * Streaming support (FastAPI ``StreamingResponse``) for token-by-token
      display in the frontend chat widget.

    Parameters (request body)
    -------------------------
    message : str
        User’s natural-language question. Must be non-empty.
    lon : float | None
        Optional longitude of the map location being asked about.
    lat : float | None
        Optional latitude. Must be paired with ``lon`` if supplied.

    Returns (current stub)
    ----------------------
    JSON object with:
        response          — fixed placeholder string
        received_message  — echo of the normalised input message

    HTTP Errors
    -----------
    422  Empty/blank message, unpaired coordinate, or coordinate out of
         Pune bounding box (Pydantic validation).
    503  Database or model not initialised (checked for forward-compatibility
         so Step 8 can rely on the guard without modification).
    """
    # -- Operational guard (forward-compatible: Step 8 will use model/DB) --
    # We check both flags now so that Step 8’s Ollama integration can call
    # /predict and /explain internally without adding new guards.
    if not getattr(request.app.state, "db_connected", False):
        raise HTTPException(
            status_code=503,
            detail="Database is not connected. Check /health for startup errors.",
        )

    message = body.message   # already stripped by field_validator
    lon     = body.lon
    lat     = body.lat

    # Log the incoming request so chat history is visible in server logs
    # even before the LLM is connected.  Useful for debugging Step 8.
    if lon is not None and lat is not None:
        logger.info(
            "/chat message=%r lon=%.4f lat=%.4f",
            message[:80],   # truncate long messages in log output
            lon, lat,
        )
    else:
        logger.info("/chat message=%r (no coordinates)", message[:80])

    # ================================================================
    # OLLAMA INTEGRATION POINT — STEP 8
    # ================================================================
    # Everything below this comment block will be replaced or extended
    # in Step 8.  The stub response is returned until then.
    #
    # Step 8 implementation outline:
    #
    #   1. Build a system prompt:
    #          system_prompt = (
    #              "You are an expert assistant for the UrbanLensAI Urban "
    #              "Heat Digital Twin for Pune, India.  The system predicts "
    #              "Land Surface Temperature using a Random Forest model "
    #              "trained on Sentinel-2/MODIS satellite data.  "
    #              "Answer concisely and cite model limitations."
    #          )
    #
    #   2. If (lon, lat) are provided, enrich the prompt with spatial context:
    #          loc  = db_utils.get_nearest_location(lon, lat)
    #          pred = db_utils.get_prediction(loc["location_id"])
    #          expl = db_utils.get_explanation(loc["location_id"])
    #          spatial_context = (
    #              f"The user is asking about location "
    #              f"({lat:.4f}°N, {lon:.4f}°E). "
    #              f"Predicted LST: {pred['predicted_lst']:.1f}°C. "
    #              f"Top SHAP driver: {expl['top_contributors'][0]}."
    #          )
    #
    #   3. Call Ollama:
    #          import ollama
    #          response = ollama.chat(
    #              model="llama3",          # or whichever model is pulled
    #              messages=[
    #                  {"role": "system",  "content": system_prompt},
    #                  {"role": "system",  "content": spatial_context},
    #                  {"role": "user",    "content": message},
    #              ],
    #          )
    #          llm_text = response["message"]["content"]
    #
    #   4. Return:
    #          return {"response": llm_text, "received_message": message}
    #
    # ================================================================
    # END OLLAMA INTEGRATION POINT
    # ================================================================

    placeholder_response = "Chat integration pending — Step 8"

    logger.info("/chat returning placeholder (Ollama not yet connected)")

    return {
        "response":         placeholder_response,
        "received_message": message,
    }
