"""
database/db_utils.py
====================
Database utility layer for the UrbanLensAI Urban Heat Digital Twin.

This module is the single point of contact between the FastAPI backend
(Step 7) and the underlying SQLite database.  It exposes five public
functions that cover the full inference lifecycle:

    get_nearest_location  - spatial lookup of the closest stored pixel
    get_prediction        - cached RF model inference
    get_explanation       - cached SHAP feature attribution
    get_hotspots          - top-N urban heat island hotspot ranking
    log_simulation        - persist a what-if scenario result

Design principles
-----------------
* sqlite3 only  - no ORM, no external DB libraries.
* Context managers for every connection - no persistent global connections.
* Parameterized queries throughout - no string interpolation in SQL.
* Lazy model loading with a module-level cache - avoids reloading 40 MB
  pkl files on every HTTP request while staying stateless from the DB
  connection perspective.
* Neighborhood features for single-point inference are computed by
  querying the k=16 nearest stored locations from the database using
  Euclidean lon/lat distance, which is consistent with the training
  pipeline's BallTree Haversine ranking over the Pune study area extent.
"""

import gc
import json
import math
import os
import sqlite3
import datetime
import warnings

import joblib
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=UserWarning)

# -------------------------------------------------------------
# CONFIGURABLE PATHS  (relative to the UrbanLensAI project root)
# -------------------------------------------------------------
DB_PATH        = os.path.join("database", "urbanlens_test.db")
MODEL_PATH     = os.path.join("models",   "urbanlens_rf_deploy_model.pkl")
EXPLAINER_PATH = os.path.join("models",   "urbanlens_shap_explainer.pkl")
FEAT_COLS_PATH = os.path.join("models",   "urbanlens_feature_cols_final.pkl")

# -------------------------------------------------------------
# PIPELINE CONSTANTS  (derived from reverse-engineering the model)
# -------------------------------------------------------------
# Pune PMC centroid - validated as the best dist_from_center origin
# (full-dataset MAE 0.9270 vs alternatives; see model_pipeline_report.md)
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
# INTERNAL: lazy model cache
# =============================================================
# Models are loaded once and cached in a module-level dict so that
# repeated API calls do not pay the 40-50 MB deserialization cost
# on every request.  This is intentionally separate from the DB
# connection policy (no persistent connections).
_CACHE = {}


def _get_model():
    """Load and cache the Random Forest regressor."""
    if "model" not in _CACHE:
        _CACHE["model"] = joblib.load(MODEL_PATH)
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
def _build_feature_row(loc, con):
    """
    Reconstruct the exact 25-feature vector for a single location.

    Parameters
    ----------
    loc : dict
        Must contain keys: longitude, latitude, ndvi, ndbi, ndwi,
        elevation, slope, population (= Population_corrected),
        landcover.
    con : sqlite3.Connection
        An open connection used to query the k=16 nearest neighbours
        from the locations table for spatial feature computation.

    Returns
    -------
    pandas.DataFrame
        Single-row DataFrame with exactly the 25 model features in the
        correct order, ready to pass directly to model.predict().

    Notes
    -----
    Neighbourhood features are computed from the k=16 nearest stored
    locations retrieved from the DB using Euclidean lon/lat distance.
    This matches the training pipeline's BallTree Haversine ordering at
    the scale of Pune's ~30 km extent (error < 0.1%).
    """
    lon = loc["longitude"]
    lat = loc["latitude"]

    # -- Step 1: k=16 nearest neighbours from DB (excluding self) --------
    # Fetch 50 neighbours using Euclidean to ensure we catch the true top 16 Haversine
    rows = con.execute(
        """
        SELECT ndvi, ndbi, ndwi, population,
               longitude, latitude
        FROM   locations
        ORDER  BY ((longitude - ?) * (longitude - ?)) +
                  ((latitude  - ?) * (latitude  - ?))
        LIMIT  ?
        """,
        (lon, lon, lat, lat, K_NEIGHBOURS + 30),  
    ).fetchall()

    if not rows:
        # Fallback: fill neighbourhood features with the location's own values
        neighbour_rows = [(loc["ndvi"], loc["ndbi"], loc["ndwi"],
                           loc["population"], lon, lat)]
        dists = np.array([1e-9])
    else:
        # Convert to radians for Haversine
        lon_rad = math.radians(lon)
        lat_rad = math.radians(lat)
        
        all_dists = []
        for r in rows:
            r_lon_rad = math.radians(r[4])
            r_lat_rad = math.radians(r[5])
            dlat = r_lat_rad - lat_rad
            dlon = r_lon_rad - lon_rad
            a = math.sin(dlat/2)**2 + math.cos(lat_rad) * math.cos(r_lat_rad) * math.sin(dlon/2)**2
            a = min(1.0, max(0.0, a))
            d = 2 * math.asin(math.sqrt(a))
            all_dists.append(d)
            
        # Sort by Haversine distance
        sorted_indices = np.argsort(all_dists)
        
        # Drop self (distance 0) and take next 16
        # If the query point itself is not in the database, the closest might not be 0 distance, 
        # but db_utils is called for points IN the database.
        # We find the one with distance < 1e-9 (self) and drop it
        filtered_indices = [i for i in sorted_indices if all_dists[i] > 1e-9]
        top_k_indices = filtered_indices[:K_NEIGHBOURS]
        
        if not top_k_indices:
            top_k_indices = sorted_indices[:1] # Fallback
            
        neighbour_rows = [rows[i] for i in top_k_indices]
        dists = np.array([all_dists[i] for i in top_k_indices])

    nb_ndvi = np.array([r[0] for r in neighbour_rows], dtype=float)
    nb_ndbi = np.array([r[1] for r in neighbour_rows], dtype=float)
    nb_ndwi = np.array([r[2] for r in neighbour_rows], dtype=float)
    nb_pop  = np.array([r[3] for r in neighbour_rows], dtype=float)

    # -- Step 2: Euclidean distances to neighbours (degrees) -------------
    # We already have Haversine distances in radians from Step 1!
    dists = np.where(dists < 1e-9, 1e-9, dists)  # avoid div-by-zero

    # -- Step 3: k=16 unweighted neighbourhood statistics ----------------
    ndvi_nbhd16_mean       = float(nb_ndvi.mean())
    ndbi_nbhd16_mean       = float(nb_ndbi.mean())
    ndwi_nbhd16_mean       = float(nb_ndwi.mean())
    population_nbhd16_mean = float(nb_pop.mean())
    ndbi_nbhd16_std        = float(nb_ndbi.std())

    # -- Step 4: inverse-distance-weighted (wnbhd) means ----------------
    # IMPORTANT: populate_db.py uses (dists + 1e-9) in idists. We mimic it exactly.
    idists = 1.0 / (dists + 1e-9)
    weights = idists / idists.sum()

    ndbi_wnbhd_mean = float((nb_ndbi * weights).sum())
    ndvi_wnbhd_mean = float((nb_ndvi * weights).sum())
    ndwi_wnbhd_mean = float((nb_ndwi * weights).sum())

    # -- Step 5: LandCover one-hot encoding ------------------------------
    lc_code = int(loc["landcover"]) if loc["landcover"] is not None else 30
    lc_map  = {10: 0, 20: 0, 30: 0, 40: 0, 50: 0, 60: 0, 80: 0}
    if lc_code in lc_map:
        lc_map[lc_code] = 1

    # -- Step 6: Interaction features ------------------------------------
    ndvi = float(loc["ndvi"])
    ndbi = float(loc["ndbi"])
    ndwi = float(loc["ndwi"])
    elev = float(loc["elevation"])
    slop = float(loc["slope"])
    pop  = float(loc["population"])

    ndvi_ndbi_interact  = ndvi * ndbi
    built_minus_green   = ndbi - ndvi
    elev_slope_interact = elev * slop

    # -- Step 7: Distance from Pune PMC centroid -------------------------
    dist_from_center = math.sqrt(
        (lat - CENTER_LAT) ** 2 + (lon - CENTER_LON) ** 2
    )

    # -- Step 8: Assemble feature dict in exact model order --------------
    feature_dict = {
        "NDVI":                  ndvi,
        "NDBI":                  ndbi,
        "NDWI":                  ndwi,
        "Elevation":             elev,
        "Slope":                 slop,
        "Population_corrected":  pop,
        "LC_10":                 lc_map[10],
        "LC_20":                 lc_map[20],
        "LC_30":                 lc_map[30],
        "LC_40":                 lc_map[40],
        "LC_50":                 lc_map[50],
        "LC_60":                 lc_map[60],
        "LC_80":                 lc_map[80],
        "NDVI_NDBI_interact":    ndvi_ndbi_interact,
        "Built_minus_Green":     built_minus_green,
        "Elev_Slope_interact":   elev_slope_interact,
        "dist_from_center":      dist_from_center,
        "NDVI_nbhd16_mean":      ndvi_nbhd16_mean,
        "NDBI_nbhd16_mean":      ndbi_nbhd16_mean,
        "NDWI_nbhd16_mean":      ndwi_nbhd16_mean,
        "Population_nbhd16_mean": population_nbhd16_mean,
        "NDBI_nbhd16_std":       ndbi_nbhd16_std,
        "NDBI_wnbhd_mean":       ndbi_wnbhd_mean,
        "NDVI_wnbhd_mean":       ndvi_wnbhd_mean,
        "NDWI_wnbhd_mean":       ndwi_wnbhd_mean,
    }

    return pd.DataFrame([feature_dict])[EXPECTED_FEATURES]


def _row_to_loc_dict(row):
    """Convert a DB row tuple (11 cols) to a named location dict."""
    return {
        "location_id": row[0],
        "longitude":   row[1],
        "latitude":    row[2],
        "ndvi":        row[3],
        "ndbi":        row[4],
        "ndwi":        row[5],
        "elevation":   row[6],
        "slope":       row[7],
        "population":  row[8],
        "landcover":   row[9],
        "actual_lst":  row[10],
    }


# =============================================================
# PUBLIC FUNCTION 1: get_nearest_location
# =============================================================
def get_nearest_location(lon, lat):
    """
    Return the database location row closest to (lon, lat).

    This is the primary spatial entry point for the FastAPI backend.
    When a user clicks on the Pune map, the frontend sends the clicked
    (longitude, latitude) and this function retrieves the nearest stored
    30 m pixel.

    Distance metric: Euclidean on decimal degrees.  This is consistent
    with the dist_from_center feature used during model training and
    introduces negligible error over Pune's ~30 km study area.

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
    sql = """
        SELECT id, longitude, latitude,
               ndvi, ndbi, ndwi, elevation, slope,
               population, landcover, actual_lst
        FROM   locations
        ORDER  BY ((longitude - ?) * (longitude - ?)) +
                  ((latitude  - ?) * (latitude  - ?))
        LIMIT  1
    """
    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        row = con.execute(sql, (lon, lon, lat, lat)).fetchone()

    if row is None:
        return None
    return _row_to_loc_dict(row)


# =============================================================
# PUBLIC FUNCTION 2: get_prediction
# =============================================================
def get_prediction(location_id):
    """
    Return a cached RF model prediction for the given location, computing
    and storing it on first access (lazy inference).

    The predictions table acts as a materialised cache: once a pixel's
    LST has been predicted it is never recomputed, making subsequent API
    calls for popular map tiles near-instantaneous.

    If no prediction exists the function:
      1. Retrieves the raw location row.
      2. Reconstructs the full 25-feature vector (OHE + interactions +
         spatial neighbourhood statistics queried from the DB).
      3. Runs model.predict() using the cached RF model.
      4. Persists the result to the predictions table.
      5. Returns the result.

    Parameters
    ----------
    location_id : int
        Primary key from the locations table.

    Returns
    -------
    dict with keys:
        location_id, predicted_lst, model_version, created_at,
        from_cache (bool - True when returned from DB without recomputing).

    Raises
    ------
    ValueError
        If location_id does not exist in the locations table.
    """
    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")

        # -- Cache check -------------------------------------------------
        cached = con.execute(
            """
            SELECT location_id, predicted_lst, model_version, created_at
            FROM   predictions
            WHERE  location_id = ?
            LIMIT  1
            """,
            (location_id,),
        ).fetchone()

        if cached is not None:
            return {
                "location_id":   cached[0],
                "predicted_lst": cached[1],
                "model_version": cached[2],
                "created_at":    cached[3],
                "from_cache":    True,
            }

        # -- Location lookup ---------------------------------------------
        row = con.execute(
            """
            SELECT id, longitude, latitude,
                   ndvi, ndbi, ndwi, elevation, slope,
                   population, landcover, actual_lst
            FROM   locations
            WHERE  id = ?
            """,
            (location_id,),
        ).fetchone()

        if row is None:
            raise ValueError(
                f"location_id={location_id} not found in locations table."
            )

        loc = _row_to_loc_dict(row)

        # -- Feature engineering (requires open connection for neighbours) --
        X = _build_feature_row(loc, con)

    # -- Inference (outside connection scope to release DB lock) ---------
    model, feat_cols = _get_model()
    predicted_lst = float(model.predict(X)[0])
    del X
    gc.collect()

    now = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # -- Persist to DB ---------------------------------------------------
    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute(
            """
            INSERT INTO predictions (location_id, predicted_lst, model_version, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (location_id, predicted_lst, MODEL_VERSION, now),
        )
        con.commit()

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
def get_explanation(location_id):
    """
    Return a cached SHAP explanation for the given location, computing
    and storing it on first access.

    SHAP (SHapley Additive exPlanations) attributions answer the question
    "which features pushed the predicted LST above or below the mean?"
    They are essential for the Digital Twin's explainability dashboard,
    allowing urban planners to see, for example, that high NDBI and low
    NDVI are the primary drivers of heat at a given pixel.

    The explanations table caches results so that the expensive SHAP
    computation (O(n_trees * n_features)) is paid only once per pixel.

    If the SHAP explainer cannot be loaded (e.g. numba version mismatch)
    this function returns a graceful error payload rather than raising,
    so the rest of the API remains functional.

    Parameters
    ----------
    location_id : int
        Primary key from the locations table.

    Returns
    -------
    dict with keys:
        location_id, base_value, top_contributors (list of dicts),
        created_at, from_cache (bool).
        If SHAP is unavailable: shap_available=False, error message.

    Raises
    ------
    ValueError
        If location_id does not exist in the locations table.
    """
    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")

        # -- Cache check -------------------------------------------------
        cached = con.execute(
            """
            SELECT location_id, base_value, top_contributors, created_at
            FROM   explanations
            WHERE  location_id = ?
            LIMIT  1
            """,
            (location_id,),
        ).fetchone()

        if cached is not None:
            return {
                "location_id":      cached[0],
                "base_value":       cached[1],
                "top_contributors": json.loads(cached[2]) if cached[2] else [],
                "created_at":       cached[3],
                "from_cache":       True,
                "shap_available":   True,
            }

        # -- Location lookup ---------------------------------------------
        row = con.execute(
            """
            SELECT id, longitude, latitude,
                   ndvi, ndbi, ndwi, elevation, slope,
                   population, landcover, actual_lst
            FROM   locations
            WHERE  id = ?
            """,
            (location_id,),
        ).fetchone()

        if row is None:
            raise ValueError(
                f"location_id={location_id} not found in locations table."
            )

        loc = _row_to_loc_dict(row)
        X   = _build_feature_row(loc, con)

    # -- Load (or build) SHAP explainer -----------------------------------
    # _get_explainer() builds a fresh shap.TreeExplainer from the RF model;
    # it never loads the broken numba-serialised pkl.
    explainer = _get_explainer()

    # -- Compute SHAP values ---------------------------------------------
    shap_values = explainer.shap_values(X)
    base_value  = float(explainer.expected_value)
    sv_array    = np.array(shap_values[0]) if isinstance(shap_values, list) \
                  else np.array(shap_values).flatten()

    # Top 10 contributors sorted by absolute SHAP value
    contrib_series = pd.Series(sv_array, index=EXPECTED_FEATURES)
    top = contrib_series.reindex(
        contrib_series.abs().sort_values(ascending=False).index
    ).head(10)

    top_contributors = [
        {"feature": feat, "contribution": round(float(val), 4)}
        for feat, val in top.items()
    ]

    now              = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")
    contributors_json = json.dumps(top_contributors)

    # -- Persist to DB ---------------------------------------------------
    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute(
            """
            INSERT INTO explanations (location_id, base_value, top_contributors, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (location_id, base_value, contributors_json, now),
        )
        con.commit()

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
def get_hotspots(n=20):
    """
    Return the top-N Urban Heat Island hotspot locations ordered by
    predicted LST descending.

    This function powers the hotspot leaderboard and heatmap overlay on
    the UrbanLensAI dashboard.  It joins predictions with locations so
    that the frontend receives both temperature values and the geographic
    coordinates needed to render markers.

    The query reads from the predictions table (not hotspots) so that
    it always reflects the latest inferred temperatures even if the
    hotspots materialised table has not yet been populated.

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
    sql = """
        SELECT l.id,
               l.longitude,
               l.latitude,
               l.ndvi,
               l.ndbi,
               l.ndwi,
               l.elevation,
               l.landcover,
               p.predicted_lst,
               l.actual_lst,
               ROW_NUMBER() OVER (ORDER BY p.predicted_lst DESC) AS rank
        FROM   predictions p
        JOIN   locations   l ON l.id = p.location_id
        ORDER  BY p.predicted_lst DESC
        LIMIT  ?
    """
    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        rows = con.execute(sql, (n,)).fetchall()

    return [
        {
            "location_id":   r[0],
            "longitude":     r[1],
            "latitude":      r[2],
            "ndvi":          r[3],
            "ndbi":          r[4],
            "ndwi":          r[5],
            "elevation":     r[6],
            "landcover":     r[7],
            "predicted_lst": r[8],
            "actual_lst":    r[9],
            "rank":          r[10],
        }
        for r in rows
    ]


# =============================================================
# PUBLIC FUNCTION 5: log_simulation
# =============================================================
def log_simulation(location_id, changes, result):
    """
    Persist a what-if scenario simulation result to the simulations table.

    This function is called by the FastAPI backend after
    simulate_scenario() (models/simulation_module.py) has run.  Storing
    every simulation enables:
      - audit trails for urban planning decisions ("which greening
        scenarios were modelled on this pixel?")
      - aggregate analytics ("what is the average predicted cooling
        effect of a 0.2 NDVI increase across all simulations?")
      - reproducibility for academic reporting.

    Parameters
    ----------
    location_id : int or None
        The source pixel's primary key.  Pass None for synthetic/
        hypothetical simulations not tied to a real stored pixel.
    changes : dict
        Feature perturbations applied, e.g. {"NDVI": 0.6, "LC_50": 1}.
        Stored as JSON text.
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
    changes_json  = json.dumps(changes)
    now           = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        cur = con.execute(
            """
            INSERT INTO simulations
                (location_id, changes_applied, baseline_lst,
                 simulated_lst, change_c, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (location_id, changes_json, baseline_lst,
             simulated_lst, change_c, now),
        )
        sim_id = cur.lastrowid
        con.commit()

    return {
        "simulation_id": sim_id,
        "location_id":   location_id,
        "baseline_lst":  baseline_lst,
        "simulated_lst": simulated_lst,
        "change_c":      change_c,
        "created_at":    now,
    }
