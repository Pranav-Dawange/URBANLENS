"""
database/populate_db.py
=======================
Production database population script for UrbanLensAI.

Processes the complete 555,939-row Pune benchmarked dataset:

  Phase 1 : Load CSV + deterministic feature engineering
            (LandCover OHE, interaction terms, dist_from_center)
  Phase 2 : BallTree on full dataset -> compute k=16 spatial
            neighbourhood features (unweighted + distance-weighted)
  Phase 3 : Chunked RF prediction (50k rows per chunk) +
            executemany() inserts for locations and predictions
  Phase 4 : Identify top-100 hotspots, insert into hotspots table

Usage
-----
    python database/populate_db.py          # interactive overwrite guard
    python database/populate_db.py --force  # skip overwrite prompt

SHAP explanations are NOT batch-computed here.  They remain on-demand
via database/db_utils.py get_explanation(), which caches results per
pixel in the explanations table.  Pre-computing 555,939 SHAP vectors
would add ~2-4 GB of storage and significant runtime with no gain for
the typical API usage pattern (one pixel at a time).
"""

import gc
import os
import sys
import json
import sqlite3
import datetime
import traceback
import warnings

warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import joblib
from sklearn.neighbors import BallTree

# -------------------------------------------------------------
# CONFIGURABLE PATHS  (relative to UrbanLensAI/ project root)
# -------------------------------------------------------------
CSV_PATH       = os.path.join("data",     "UrbanLensAI_Pune_Dataset_Benchmarked.csv")
MODEL_PATH     = os.path.join("models",   "urbanlens_rf_deploy_model.pkl")
FEAT_COLS_PATH = os.path.join("models",   "urbanlens_feature_cols_final.pkl")
SCHEMA_PATH    = os.path.join("database", "schema.sql")
DB_PATH        = os.path.join("database", "urbanlens.db")      # production DB

# -------------------------------------------------------------
# PIPELINE CONSTANTS  (reverse-engineered from pkl artifacts)
# -------------------------------------------------------------
CENTER_LAT    = 18.5204    # Pune PMC centroid (validated, MAE 0.9270)
CENTER_LON    = 73.8567
MODEL_VERSION = "urbanlens_rf_v1"
CHUNK_SIZE    = 50_000     # rows per prediction + insert batch
TOP_N_HOTSPOT = 100        # number of hotspot rows to materialise

REQUIRED_CSV_COLS = [
    "LST_C", "NDVI", "NDBI", "NDWI",
    "Elevation", "Slope", "Population_corrected",
    "LandCover", "Longitude", "Latitude",
]

EXPECTED_FEATURES = [
    "NDVI", "NDBI", "NDWI", "Elevation", "Slope", "Population_corrected",
    "LC_10", "LC_20", "LC_30", "LC_40", "LC_50", "LC_60", "LC_80",
    "NDVI_NDBI_interact", "Built_minus_Green", "Elev_Slope_interact",
    "dist_from_center",
    "NDVI_nbhd16_mean", "NDBI_nbhd16_mean", "NDWI_nbhd16_mean",
    "Population_nbhd16_mean", "NDBI_nbhd16_std",
    "NDBI_wnbhd_mean", "NDVI_wnbhd_mean", "NDWI_wnbhd_mean",
]

_SEP  = "=" * 65
_DASH = "-" * 65


# =============================================================
# HELPERS
# =============================================================
def _ts():
    """Return a short HH:MM:SS timestamp string."""
    return datetime.datetime.now().strftime("%H:%M:%S")


def _check_overwrite():
    """
    Guard against accidental overwrites of an existing production DB.
    Exits with code 0 if the user declines.  Pass --force to skip.
    """
    if "--force" in sys.argv:
        return
    if not os.path.exists(DB_PATH):
        return
    try:
        with sqlite3.connect(DB_PATH) as con:
            count = con.execute(
                "SELECT COUNT(*) FROM locations"
            ).fetchone()[0]
        if count > 0:
            print(f"\n[WARN] {DB_PATH} already exists with {count:,} rows in locations.")
            print("       Re-running will DROP all tables and repopulate from scratch.")
            answer = input("       Type YES to continue, anything else to abort: ").strip()
            if answer != "YES":
                print("       Aborted.")
                sys.exit(0)
    except sqlite3.OperationalError:
        pass   # table doesn't exist yet - safe to proceed


def _init_db():
    """
    Apply schema.sql to urbanlens.db, dropping all existing tables first
    so the population always starts from a clean state.
    """
    schema_sql = open(SCHEMA_PATH, "r", encoding="utf-8").read()
    with sqlite3.connect(DB_PATH) as con:
        # Drop existing tables in dependency order (children before parents)
        for tbl in ("hotspots", "predictions", "explanations", "simulations", "locations"):
            con.execute(f"DROP TABLE IF EXISTS {tbl}")
        for idx in ("idx_locations_lon_lat", "idx_predictions_predicted_lst",
                    "idx_hotspots_predicted_lst"):
            con.execute(f"DROP INDEX IF EXISTS {idx}")
        con.executescript(schema_sql)
        con.commit()
    print(f"  [{_ts()}] Schema initialised: {DB_PATH}")


# =============================================================
# PHASE 1 -- Load CSV and compute deterministic features
# =============================================================
def phase1_load_and_engineer(csv_path):
    """
    Load the full 555,939-row CSV and compute all features that do not
    require spatial neighbourhood information:

      - LandCover one-hot encoding (7 binary columns)
      - NDVI_NDBI_interact, Built_minus_Green, Elev_Slope_interact
      - dist_from_center (Euclidean in degrees from PMC centroid)

    Returns the augmented DataFrame.  Latitude and Longitude columns
    are retained for the BallTree step and the locations table insert.
    """
    print(f"\n[Phase 1] Loading CSV...")
    df = pd.read_csv(csv_path)
    n = len(df)
    print(f"  [{_ts()}] Rows loaded       : {n:,}")
    print(f"  [{_ts()}] Columns found     : {list(df.columns)}")

    missing = [c for c in REQUIRED_CSV_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required CSV columns: {missing}")
    print(f"  [{_ts()}] [OK] All required columns present.")

    # LandCover OHE
    # LandCover stored as float64 in CSV; pd.get_dummies produces integer
    # column names (LC_10, LC_20, ...) without explicit int cast.
    lc_dummies = pd.get_dummies(df["LandCover"], prefix="LC").astype(int)
    for lc_col in ["LC_10", "LC_20", "LC_30", "LC_40", "LC_50", "LC_60", "LC_80"]:
        if lc_col not in lc_dummies.columns:
            lc_dummies[lc_col] = 0
    df = pd.concat([df, lc_dummies], axis=1)
    del lc_dummies
    print(f"  [{_ts()}] [OK] LandCover OHE: LC_10 .. LC_80")

    # Interaction features
    df["NDVI_NDBI_interact"]  = df["NDVI"]      * df["NDBI"]
    df["Built_minus_Green"]   = df["NDBI"]      - df["NDVI"]
    df["Elev_Slope_interact"] = df["Elevation"] * df["Slope"]
    print(f"  [{_ts()}] [OK] Interaction features computed.")

    # Distance from Pune PMC centroid (Euclidean in decimal degrees)
    df["dist_from_center"] = np.sqrt(
        (df["Latitude"]  - CENTER_LAT) ** 2 +
        (df["Longitude"] - CENTER_LON) ** 2
    )
    print(f"  [{_ts()}] [OK] dist_from_center computed "
          f"(range {df['dist_from_center'].min():.4f} - "
          f"{df['dist_from_center'].max():.4f})")

    gc.collect()
    return df


# =============================================================
# PHASE 2 -- BallTree neighbourhood features (full dataset)
# =============================================================
def phase2_neighbourhood_features(df):
    """
    Build a scikit-learn BallTree on (Latitude, Longitude) in radians
    using the Haversine metric, then compute the 8 spatial neighbourhood
    features for every row.

    Why full-dataset BallTree?
      The k=16 nearest-neighbour statistics were computed over the
      complete 555,939-pixel raster at training time.  Using a subset
      would change the neighbour set and produce different feature values,
      degrading model accuracy.  Building the tree once and querying it
      in bulk is the only approach that replicates the training pipeline
      exactly.

    Memory budget (555,939 rows):
      coords_rad         ~  8.9 MB
      dists16 (555k x 17) ~ 76 MB  -- freed after weight computation
      idx16   (555k x 17) ~ 76 MB  -- freed after indexing
      per-variable neighbour array (555k x 16) ~ 71 MB x 3 peak
      Total peak: ~400-500 MB before gc.collect()

    Adds 8 columns to df in place and returns df.
    """
    n = len(df)
    print(f"\n[Phase 2] Computing spatial neighbourhood features on {n:,} rows...")

    coords_rad = np.radians(df[["Latitude", "Longitude"]].values)

    print(f"  [{_ts()}] Building BallTree (Haversine)...")
    tree = BallTree(coords_rad, metric="haversine")

    print(f"  [{_ts()}] Querying k=17 neighbours (includes self)...")
    dists16, idx16 = tree.query(coords_rad, k=17)
    del tree, coords_rad
    gc.collect()
    print(f"  [{_ts()}] Query complete.")

    # Exclude self (column 0 is always the point itself)
    neighbours = idx16[:, 1:]    # shape (n, 16)
    dists_nbhd = dists16[:, 1:]  # shape (n, 16)  -- Haversine in radians
    del idx16, dists16
    gc.collect()

    # Pre-extract raw value arrays for vectorised indexing
    ndvi_vals = df["NDVI"].values.astype(float)
    ndbi_vals = df["NDBI"].values.astype(float)
    ndwi_vals = df["NDWI"].values.astype(float)
    pop_vals  = df["Population_corrected"].values.astype(float)

    # k=16 unweighted means and std
    print(f"  [{_ts()}] Computing unweighted k=16 means/std...")
    df["NDVI_nbhd16_mean"]       = ndvi_vals[neighbours].mean(axis=1)
    df["NDBI_nbhd16_mean"]       = ndbi_vals[neighbours].mean(axis=1)
    df["NDWI_nbhd16_mean"]       = ndwi_vals[neighbours].mean(axis=1)
    df["Population_nbhd16_mean"] = pop_vals[neighbours].mean(axis=1)
    df["NDBI_nbhd16_std"]        = ndbi_vals[neighbours].std(axis=1)
    gc.collect()

    # k=16 inverse-distance-weighted means (wnbhd)
    # Distances are in Haversine radians; add epsilon to avoid div-by-zero
    print(f"  [{_ts()}] Computing distance-weighted k=16 means (wnbhd)...")
    idists  = 1.0 / (dists_nbhd + 1e-9)
    weights = idists / idists.sum(axis=1, keepdims=True)
    del idists, dists_nbhd
    gc.collect()

    df["NDBI_wnbhd_mean"] = (ndbi_vals[neighbours] * weights).sum(axis=1)
    df["NDVI_wnbhd_mean"] = (ndvi_vals[neighbours] * weights).sum(axis=1)
    df["NDWI_wnbhd_mean"] = (ndwi_vals[neighbours] * weights).sum(axis=1)

    del neighbours, weights, ndvi_vals, ndbi_vals, ndwi_vals, pop_vals
    gc.collect()

    print(f"  [{_ts()}] [OK] All 8 neighbourhood features computed.")
    return df


# =============================================================
# PHASE 3 -- Chunked prediction + DB insert
# =============================================================
def phase3_predict_and_insert(df, model, feat_cols):
    """
    Process the full feature matrix in CHUNK_SIZE-row batches:

      For each chunk:
        1. Slice the feature columns in exact model order.
        2. Run model.predict() on the chunk.
        3. Build location_rows and prediction_rows tuples.
        4. executemany() into locations and predictions within a
           single transaction per chunk.
        5. Delete intermediate arrays and call gc.collect().

    Using chunk-level transactions (not row-level) balances write
    throughput against memory consumption.  SQLite's default
    auto-commit mode is bypassed by using BEGIN / COMMIT explicitly
    through the context manager.

    Returns a numpy array of all predictions for hotspot computation.
    """
    n          = len(df)
    n_chunks   = math.ceil(n / CHUNK_SIZE)
    all_preds  = np.empty(n, dtype=np.float64)
    now_str    = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # Validate feature order before any insert
    X_test = df[feat_cols].iloc[:1]
    if list(X_test.columns) != feat_cols:
        raise ValueError("Feature order mismatch - aborting before any insert.")
    del X_test

    print(f"\n[Phase 3] Chunked prediction + insert ({n:,} rows, "
          f"chunk={CHUNK_SIZE:,}, {n_chunks} chunks)...")

    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")    # faster concurrent writes
        con.execute("PRAGMA synchronous = NORMAL")  # safe but faster than FULL

        t0 = datetime.datetime.utcnow()
        for chunk_idx in range(n_chunks):
            start = chunk_idx * CHUNK_SIZE
            end   = min(start + CHUNK_SIZE, n)
            chunk = df.iloc[start:end]

            # -- Predict -------------------------------------------------
            X_chunk = chunk[feat_cols].values
            preds   = model.predict(X_chunk)
            all_preds[start:end] = preds
            del X_chunk
            gc.collect()

            # -- Build insert tuples -------------------------------------
            location_rows = [
                (
                    int(chunk.index[i]),                         # id (CSV row index)
                    float(chunk["Longitude"].iat[i]),            # longitude
                    float(chunk["Latitude"].iat[i]),             # latitude
                    float(chunk["NDVI"].iat[i]),                 # ndvi
                    float(chunk["NDBI"].iat[i]),                 # ndbi
                    float(chunk["NDWI"].iat[i]),                 # ndwi
                    float(chunk["Elevation"].iat[i]),            # elevation
                    float(chunk["Slope"].iat[i]),                # slope
                    float(chunk["Population_corrected"].iat[i]), # population
                    int(chunk["LandCover"].iat[i]),              # landcover
                    float(chunk["LST_C"].iat[i]),                # actual_lst
                )
                for i in range(len(chunk))
            ]

            prediction_rows = [
                (
                    int(chunk.index[i]),      # location_id
                    float(preds[i]),          # predicted_lst
                    MODEL_VERSION,            # model_version
                    now_str,                  # created_at
                )
                for i in range(len(chunk))
            ]

            # -- Batch insert --------------------------------------------
            con.executemany(
                """
                INSERT INTO locations
                    (id, longitude, latitude, ndvi, ndbi, ndwi,
                     elevation, slope, population, landcover, actual_lst)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                location_rows,
            )
            con.executemany(
                """
                INSERT INTO predictions
                    (location_id, predicted_lst, model_version, created_at)
                VALUES (?, ?, ?, ?)
                """,
                prediction_rows,
            )
            con.commit()

            del location_rows, prediction_rows, preds, chunk
            gc.collect()

            elapsed = (datetime.datetime.utcnow() - t0).total_seconds()
            print(f"  [{_ts()}] Chunk {chunk_idx + 1}/{n_chunks}  "
                  f"rows {start:>7,} - {end - 1:>7,}  "
                  f"[{end:,}/{n:,} inserted]  "
                  f"elapsed {elapsed:.0f}s")

    return all_preds


# =============================================================
# PHASE 4 -- Hotspot materialisation
# =============================================================
def phase4_hotspots(all_preds, df_index):
    """
    Identify the TOP_N_HOTSPOT (100) locations with the highest
    predicted LST and insert them into the hotspots table.

    Materialising hotspots avoids an expensive ORDER BY + LIMIT query
    on 555,939 prediction rows every time the dashboard requests the
    hotspot leaderboard or heatmap overlay.

    Parameters
    ----------
    all_preds  : np.ndarray  shape (555939,) of predicted LST values
    df_index   : pd.Index    original DataFrame index (= location IDs)
    """
    print(f"\n[Phase 4] Materialising top-{TOP_N_HOTSPOT} hotspots...")

    # argsort descending: top indices first
    top_positions = np.argsort(all_preds)[::-1][:TOP_N_HOTSPOT]
    computed_at   = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    hotspot_rows = [
        (
            int(df_index[pos]),        # location_id (CSV row index)
            float(all_preds[pos]),     # predicted_lst
            rank + 1,                  # rank (1-based)
            computed_at,               # computed_at
        )
        for rank, pos in enumerate(top_positions)
    ]

    with sqlite3.connect(DB_PATH) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.executemany(
            """
            INSERT INTO hotspots (location_id, predicted_lst, rank, computed_at)
            VALUES (?, ?, ?, ?)
            """,
            hotspot_rows,
        )
        con.commit()

    print(f"  [{_ts()}] [OK] {TOP_N_HOTSPOT} hotspot rows inserted.")
    print(f"  [{_ts()}]      Hottest pixel: loc_id={int(df_index[top_positions[0]])}, "
          f"predicted_lst={float(all_preds[top_positions[0]]):.2f}C")


# =============================================================
# FINAL REPORT
# =============================================================
def _final_report(all_preds, status):
    print(f"\n{_SEP}")
    print(f"  POPULATION REPORT")
    print(f"{_SEP}")

    db_size_mb = os.path.getsize(DB_PATH) / (1024 * 1024) if os.path.exists(DB_PATH) else 0

    try:
        with sqlite3.connect(DB_PATH) as con:
            loc_count  = con.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
            pred_count = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
            hs_count   = con.execute("SELECT COUNT(*) FROM hotspots").fetchone()[0]
    except Exception:
        loc_count = pred_count = hs_count = "N/A"

    print(f"  Total locations    : {loc_count:,}" if isinstance(loc_count, int) else f"  Total locations    : {loc_count}")
    print(f"  Total predictions  : {pred_count:,}" if isinstance(pred_count, int) else f"  Total predictions  : {pred_count}")
    print(f"  Total hotspots     : {hs_count:,}"   if isinstance(hs_count,   int) else f"  Total hotspots     : {hs_count}")
    print(f"  Database size      : {db_size_mb:.1f} MB")

    if all_preds is not None and len(all_preds) > 0:
        print(f"  Highest pred LST   : {all_preds.max():.2f}C")
        print(f"  Lowest  pred LST   : {all_preds.min():.2f}C")
        print(f"  Mean    pred LST   : {all_preds.mean():.2f}C")

    print(f"\n  STATUS: {status}")
    print(_SEP)


# =============================================================
# MAIN
# =============================================================
import math   # imported here to keep top-level imports minimal

def main():
    print(_SEP)
    print("  UrbanLensAI - Production Database Population")
    print(f"  Target DB : {os.path.abspath(DB_PATH)}")
    print(_SEP)

    all_preds = None
    status    = "FAILURE"

    try:
        # -- Overwrite guard -----------------------------------------
        _check_overwrite()

        # -- Load model artifacts ------------------------------------
        print(f"\n[Pre] Loading model artifacts...")
        model     = joblib.load(MODEL_PATH)
        feat_cols = joblib.load(FEAT_COLS_PATH)
        print(f"  [{_ts()}] [OK] RF model     : n_estimators={model.n_estimators}, "
              f"n_features_in_={model.n_features_in_}")
        print(f"  [{_ts()}] [OK] Feature cols : {len(feat_cols)} features")

        if feat_cols != EXPECTED_FEATURES:
            raise ValueError(
                f"Feature order mismatch!\n"
                f"  Loaded  : {feat_cols}\n"
                f"  Expected: {EXPECTED_FEATURES}"
            )
        print(f"  [{_ts()}] [OK] Feature order verified (25/25).")

        # -- Initialise DB -------------------------------------------
        print(f"\n[Pre] Initialising database schema...")
        _init_db()

        # -- Phase 1: Load + deterministic features ------------------
        df = phase1_load_and_engineer(CSV_PATH)

        # -- Phase 2: Neighbourhood features -------------------------
        df = phase2_neighbourhood_features(df)

        # -- Verify no NaN in feature matrix -------------------------
        print(f"\n[Check] Verifying feature matrix integrity...")
        nan_counts = df[feat_cols].isnull().sum()
        bad_cols   = nan_counts[nan_counts > 0]
        if len(bad_cols) > 0:
            raise ValueError(f"NaN values found in features:\n{bad_cols}")
        print(f"  [{_ts()}] [OK] 0 NaN values across all 25 features.")

        # -- Phase 3: Chunked predict + insert -----------------------
        df_index  = df.index.copy()
        all_preds = phase3_predict_and_insert(df, model, feat_cols)

        del df, model
        gc.collect()

        # -- Phase 4: Hotspots ---------------------------------------
        phase4_hotspots(all_preds, df_index)

        status = "SUCCESS"

    except KeyboardInterrupt:
        print("\n\n  [INTERRUPTED] Population stopped by user.")
        status = "INTERRUPTED"
    except Exception as exc:
        print(f"\n{_DASH}")
        print(f"  ERROR: {exc}")
        print(_DASH)
        traceback.print_exc()

    _final_report(all_preds, status)
    return status == "SUCCESS"


if __name__ == "__main__":
    ok = main()
    raise SystemExit(0 if ok else 1)
