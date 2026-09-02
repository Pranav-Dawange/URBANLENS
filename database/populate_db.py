"""
database/populate_db.py
=======================
Production database population script for UrbanLensAI - Supabase edition.

Uploads the complete 555,939-row Pune benchmarked dataset to a Supabase
(PostgreSQL) database, replacing the previous local SQLite approach.

Pipeline (identical feature engineering, new network destination):

  Phase 1 : Load CSV + deterministic feature engineering
            (LandCover OHE, interaction terms, dist_from_center)
  Phase 2 : BallTree on full dataset -> compute k=16 spatial
            neighbourhood features (unweighted + distance-weighted)
  Phase 3 : Chunked RF prediction + Supabase batch-upsert
            * 2,000 rows per network call (REST API safe size)
            * Tenacity retry: up to 5 attempts, exponential back-off
            * Per-batch timing printed so you can estimate total duration
  Phase 4 : Top-100 hotspots -> upsert into hotspots table

Usage
-----
    # Test with 5,000-row sample first (always do this before the full run):
    python database/populate_db.py --sample

    # Full 555,939-row run (only after sample passes all 6 verification checks):
    python database/populate_db.py --force

Environment
-----------
    Credentials are loaded from .env in the project root.
    Required keys: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY
    Never commit .env to git.

Estimated runtime (Supabase free-tier, Mumbai region, Pune machine)
--------------------------------------------------------------------
    Phase 1 (CSV + feature engineering)   :   ~30 s
    Phase 2 (BallTree neighbourhood)      :   ~90 s
    Phase 3 (predict + upsert 555k rows)  :  ~20-40 min
    Phase 4 (hotspots)                    :   ~5 s
"""

import gc
import math
import os
import sys
import datetime
import warnings
import time
import traceback

warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import joblib
from sklearn.neighbors import BallTree
from dotenv import load_dotenv
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)
import logging

# Load .env from project root
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("urbanlens.populate")

# ---------------------------------------------------------------------------
# Supabase client
# ---------------------------------------------------------------------------
from supabase import create_client, Client

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

if not SUPABASE_URL or not SUPABASE_KEY:
    log.error("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in .env")
    sys.exit(1)

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# ---------------------------------------------------------------------------
# Configurable paths (relative to UrbanLensAI/ project root)
# ---------------------------------------------------------------------------
_ROOT          = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH       = os.path.join(_ROOT, "data",   "UrbanLensAI_Pune_Dataset_Benchmarked.csv")
MODEL_PATH     = os.path.join(_ROOT, "models", "urbanlens_rf_deploy_model.pkl")
FEAT_COLS_PATH = os.path.join(_ROOT, "models", "urbanlens_feature_cols_final.pkl")

# ---------------------------------------------------------------------------
# Pipeline constants
# ---------------------------------------------------------------------------
CENTER_LAT    = 18.5204    # Pune PMC centroid (validated, MAE 0.9270)
CENTER_LON    = 73.8567
MODEL_VERSION = "urbanlens_rf_v1"

# Rows per DB upsert batch - keep small enough for Supabase REST API limits
# (~1 MB request body).  2,000 rows ≈ 200–400 KB JSON payload.
BATCH_SIZE    = 2_000

# Rows processed through model.predict() per chunk.
# Can be larger than BATCH_SIZE since prediction is local (no network).
PREDICT_CHUNK = 10_000

TOP_N_HOTSPOT = 100  # Number of hotspot rows to materialise

SAMPLE_N      = 5_000   # --sample flag inserts only this many rows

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


# =============================================================================
# Retry-decorated Supabase upsert
# =============================================================================
@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    retry=retry_if_exception_type(Exception),
    before_sleep=before_sleep_log(log, logging.WARNING),
)
def _upsert_batch(table: str, batch: list) -> None:
    """
    Upsert a single batch into the named Supabase table.

    Uses INSERT ... ON CONFLICT DO UPDATE semantics (upsert), making this
    idempotent - safe to re-run after a partial failure without duplicating rows.

    Tenacity retries up to 5 times with exponential back-off (2 s -> 30 s max)
    on any exception (network error, HTTP 5xx, timeout).  A failed batch
    raises after all retries so the caller can log and decide whether to abort.
    """
    response = supabase.table(table).upsert(batch).execute()
    # supabase-py raises an exception on API error, so if we get here it succeeded.
    return response


# =============================================================================
# Phase 1 - Load CSV and compute deterministic features
# =============================================================================
def phase1_load_and_engineer(csv_path: str, sample_n: int = 0) -> pd.DataFrame:
    """
    Load CSV and compute all non-spatial features:
      - LandCover one-hot encoding (7 binary columns)
      - NDVI_NDBI_interact, Built_minus_Green, Elev_Slope_interact
      - dist_from_center (Euclidean in degrees from PMC centroid)

    If sample_n > 0, only the first sample_n rows are processed.
    """
    print(f"\n[Phase 1] Loading CSV: {csv_path}")
    df = pd.read_csv(csv_path)
    n_total = len(df)
    print(f"  Rows in CSV           : {n_total:,}")
    print(f"  Columns found         : {list(df.columns)}")

    missing = [c for c in REQUIRED_CSV_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required CSV columns: {missing}")
    print("  [OK] All required columns present.")

    if sample_n > 0:
        df = df.iloc[:sample_n].copy()
        print(f"  [SAMPLE] Trimmed to first {sample_n:,} rows.")

    # LandCover OHE
    lc_dummies = pd.get_dummies(df["LandCover"], prefix="LC").astype(int)
    for lc_col in ["LC_10", "LC_20", "LC_30", "LC_40", "LC_50", "LC_60", "LC_80"]:
        if lc_col not in lc_dummies.columns:
            lc_dummies[lc_col] = 0
    df = pd.concat([df, lc_dummies], axis=1)
    del lc_dummies
    print("  [OK] LandCover OHE: LC_10 .. LC_80")

    # Interaction features
    df["NDVI_NDBI_interact"]  = df["NDVI"]      * df["NDBI"]
    df["Built_minus_Green"]   = df["NDBI"]      - df["NDVI"]
    df["Elev_Slope_interact"] = df["Elevation"] * df["Slope"]
    print("  [OK] Interaction features computed.")

    # Distance from PMC centroid
    df["dist_from_center"] = np.sqrt(
        (df["Latitude"]  - CENTER_LAT) ** 2 +
        (df["Longitude"] - CENTER_LON) ** 2
    )
    print(f"  [OK] dist_from_center: "
          f"{df['dist_from_center'].min():.4f} – {df['dist_from_center'].max():.4f}")

    gc.collect()
    return df


# =============================================================================
# Phase 2 - BallTree neighbourhood features
# =============================================================================
def phase2_neighbourhood_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Build a BallTree on (Latitude, Longitude) in radians using the Haversine
    metric, then compute k=16 spatial neighbourhood features for every row.

    This is identical to the SQLite version: the feature pipeline does not
    change - only the storage destination changes in Phase 3.
    """
    n = len(df)
    print(f"\n[Phase 2] Computing spatial neighbourhood features on {n:,} rows...")

    coords_rad = np.radians(df[["Latitude", "Longitude"]].values)

    print(f"  Building BallTree (Haversine)...")
    tree = BallTree(coords_rad, metric="haversine")

    print(f"  Querying k=17 neighbours (includes self)...")
    dists16, idx16 = tree.query(coords_rad, k=17)
    del tree, coords_rad
    gc.collect()
    print("  Query complete.")

    # Drop self (column 0)
    neighbours = idx16[:, 1:]    # (n, 16)
    dists_nbhd = dists16[:, 1:]  # (n, 16) Haversine radians
    del idx16, dists16
    gc.collect()

    ndvi_vals = df["NDVI"].values.astype(float)
    ndbi_vals = df["NDBI"].values.astype(float)
    ndwi_vals = df["NDWI"].values.astype(float)
    pop_vals  = df["Population_corrected"].values.astype(float)

    print("  Computing unweighted k=16 means/std...")
    df["NDVI_nbhd16_mean"]       = ndvi_vals[neighbours].mean(axis=1)
    df["NDBI_nbhd16_mean"]       = ndbi_vals[neighbours].mean(axis=1)
    df["NDWI_nbhd16_mean"]       = ndwi_vals[neighbours].mean(axis=1)
    df["Population_nbhd16_mean"] = pop_vals[neighbours].mean(axis=1)
    df["NDBI_nbhd16_std"]        = ndbi_vals[neighbours].std(axis=1)
    gc.collect()

    print("  Computing distance-weighted k=16 means (wnbhd)...")
    idists  = 1.0 / (dists_nbhd + 1e-9)
    weights = idists / idists.sum(axis=1, keepdims=True)
    del idists, dists_nbhd
    gc.collect()

    df["NDBI_wnbhd_mean"] = (ndbi_vals[neighbours] * weights).sum(axis=1)
    df["NDVI_wnbhd_mean"] = (ndvi_vals[neighbours] * weights).sum(axis=1)
    df["NDWI_wnbhd_mean"] = (ndwi_vals[neighbours] * weights).sum(axis=1)

    del neighbours, weights, ndvi_vals, ndbi_vals, ndwi_vals, pop_vals
    gc.collect()

    print("  [OK] All 8 neighbourhood features computed.")
    return df


# =============================================================================
# Phase 3 - Chunked prediction + Supabase batch upsert
# =============================================================================
def phase3_predict_and_upsert(df: pd.DataFrame, model, feat_cols: list) -> np.ndarray:
    """
    Run model.predict() in PREDICT_CHUNK-row batches (local, fast), then
    upsert results to Supabase in BATCH_SIZE-row network calls.

    Progress printed per batch:
        [HH:MM:SS] Batch 12/278 | rows 22000-24000 | 2.1 s | total: 24,000 / 555,939

    Returns all predictions as a numpy array (needed for hotspot computation).
    """
    n          = len(df)
    n_batches  = math.ceil(n / BATCH_SIZE)
    all_preds  = np.empty(n, dtype=np.float64)
    now_str    = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # Validate feature order before any upsert
    if list(df[feat_cols].columns) != feat_cols:
        raise ValueError("Feature order mismatch - aborting before any upsert.")

    print(f"\n[Phase 3] Predicting + upserting {n:,} rows -> Supabase")
    print(f"  Batch size : {BATCH_SIZE:,} rows / network call")
    print(f"  Batches    : {n_batches}")
    print(_DASH)

    # ------------------------------------------------------------------
    # Pre-compute all predictions in larger chunks (local, no network)
    # ------------------------------------------------------------------
    print("  Pre-computing RF predictions (local)...")
    t_pred_start = time.time()
    n_pred_chunks = math.ceil(n / PREDICT_CHUNK)
    for ci in range(n_pred_chunks):
        s = ci * PREDICT_CHUNK
        e = min(s + PREDICT_CHUNK, n)
        X_chunk = df[feat_cols].iloc[s:e].values
        all_preds[s:e] = model.predict(X_chunk)
        del X_chunk
    gc.collect()
    t_pred = time.time() - t_pred_start
    print(f"  Predictions done in {t_pred:.1f}s  "
          f"(range {all_preds.min():.2f} – {all_preds.max():.2f} degC)")
    print(_DASH)

    # ------------------------------------------------------------------
    # Upsert in BATCH_SIZE chunks
    # ------------------------------------------------------------------
    loc_cols = ["Longitude", "Latitude", "NDVI", "NDBI", "NDWI",
                "Elevation", "Slope", "Population_corrected",
                "LandCover", "LST_C"]

    rows_done = 0
    failed_batches = []
    t_phase3_start = time.time()

    for batch_idx in range(n_batches):
        s = batch_idx * BATCH_SIZE
        e = min(s + BATCH_SIZE, n)
        chunk = df.iloc[s:e]
        preds = all_preds[s:e]
        t0 = time.time()

        # Build list-of-dicts for locations
        loc_batch = [
            {
                "id":         int(chunk.index[i]),
                "longitude":  float(chunk["Longitude"].iat[i]),
                "latitude":   float(chunk["Latitude"].iat[i]),
                "ndvi":       float(chunk["NDVI"].iat[i]),
                "ndbi":       float(chunk["NDBI"].iat[i]),
                "ndwi":       float(chunk["NDWI"].iat[i]),
                "elevation":  float(chunk["Elevation"].iat[i]),
                "slope":      float(chunk["Slope"].iat[i]),
                "population": float(chunk["Population_corrected"].iat[i]),
                "landcover":  int(chunk["LandCover"].iat[i]),
                "actual_lst": float(chunk["LST_C"].iat[i]),
            }
            for i in range(len(chunk))
        ]

        # Build list-of-dicts for predictions
        pred_batch = [
            {
                "location_id":   int(chunk.index[i]),
                "predicted_lst": float(preds[i]),
                "model_version": MODEL_VERSION,
            }
            for i in range(len(chunk))
        ]

        # Upsert with retry
        try:
            _upsert_batch("locations",   loc_batch)
            _upsert_batch("predictions", pred_batch)
            elapsed = time.time() - t0
            rows_done += (e - s)
            avg_batch_time = (time.time() - t_phase3_start) / (batch_idx + 1)
            eta_seconds = avg_batch_time * (n_batches - (batch_idx + 1))
            eta_str = str(datetime.timedelta(seconds=int(eta_seconds)))
            print(f"  [{datetime.datetime.now().strftime('%H:%M:%S')}] "
                  f"Batch {batch_idx+1:>4}/{n_batches} | "
                  f"rows {s:>7}-{e:<7} | "
                  f"{elapsed:>5.1f}s | "
                  f"total: {rows_done:>7,} / {n:,} | "
                  f"ETA: {eta_str}")
        except Exception as exc:
            failed_batches.append((batch_idx, s, e, str(exc)))
            log.error(f"Batch {batch_idx+1} FAILED after retries: {exc}")
            # Continue with remaining batches - don't abort the whole run

    if failed_batches:
        print(f"\n[WARN] {len(failed_batches)} batch(es) failed:")
        for bidx, s, e, msg in failed_batches:
            print(f"  Batch {bidx+1} (rows {s}-{e}): {msg}")
        print("  Re-run the script - upsert is idempotent; already-inserted rows "
              "will be skipped cleanly.")
        return all_preds

    print(f"\n  [OK] Phase 3 complete. {rows_done:,} rows upserted.")
    return all_preds


# =============================================================================
# Phase 4 - Top-100 hotspots
# =============================================================================
def phase4_hotspots(df: pd.DataFrame, all_preds: np.ndarray) -> None:
    """
    Identify the top-100 highest-predicted-LST pixels and upsert them
    into the hotspots table with their rank.
    """
    print(f"\n[Phase 4] Computing top-{TOP_N_HOTSPOT} hotspots...")

    top_idx   = np.argpartition(all_preds, -TOP_N_HOTSPOT)[-TOP_N_HOTSPOT:]
    top_idx   = top_idx[np.argsort(all_preds[top_idx])[::-1]]
    now_str   = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    hotspot_batch = [
        {
            "location_id":   int(df.index[i]),
            "predicted_lst": float(all_preds[i]),
            "rank":          rank + 1,
            "computed_at":   now_str,
        }
        for rank, i in enumerate(top_idx)
    ]

    _upsert_batch("hotspots", hotspot_batch)
    print(f"  [OK] {TOP_N_HOTSPOT} hotspot rows upserted.")
    print(f"  Hottest pixel: location_id={df.index[top_idx[0]]} "
          f"({all_preds[top_idx[0]]:.2f} degC)")


# =============================================================================
# Main
# =============================================================================
def main():
    is_sample = "--sample" in sys.argv
    is_force  = "--force"  in sys.argv

    print(_SEP)
    if is_sample:
        print(f"  UrbanLensAI - Supabase Populate (SAMPLE: {SAMPLE_N:,} rows)")
    else:
        print( "  UrbanLensAI - Supabase Populate (FULL: 555,939 rows)")
    print(f"  Target : {SUPABASE_URL}")
    print(_SEP)

    if not is_sample and not is_force:
        print("\n[WARN] About to upsert the FULL 555,939-row dataset.")
        print("  This will take 20-40 minutes and consume significant Supabase quota.")
        print("  Run with --sample first to verify the pipeline, then --force for full run.")
        answer = input("  Type YES to continue, anything else to abort: ").strip()
        if answer != "YES":
            print("  Aborted.")
            sys.exit(0)

    sample_n = SAMPLE_N if is_sample else 0
    t_start  = time.time()

    # -- Phase 1 --
    df = phase1_load_and_engineer(CSV_PATH, sample_n=sample_n)

    # -- Phase 2 --
    df = phase2_neighbourhood_features(df)

    # -- Load model --
    print(f"\n[Model] Loading RF model...")
    model     = joblib.load(MODEL_PATH)
    feat_cols = joblib.load(FEAT_COLS_PATH)
    print(f"  Model  : {model.__class__.__name__} | trees={model.n_estimators}")
    print(f"  Features ({len(feat_cols)}): {feat_cols[:3]} ... {feat_cols[-1]}")

    if list(feat_cols) != EXPECTED_FEATURES:
        raise ValueError(
            f"feat_cols from pkl don't match EXPECTED_FEATURES.\n"
            f"pkl:      {list(feat_cols)}\n"
            f"expected: {EXPECTED_FEATURES}"
        )

    # -- Phase 3 --
    all_preds = phase3_predict_and_upsert(df, model, list(feat_cols))

    # -- Phase 4 --
    phase4_hotspots(df, all_preds)

    elapsed = time.time() - t_start
    print(f"\n{_SEP}")
    print(f"  Population complete in {elapsed/60:.1f} min")
    if is_sample:
        print(f"  Sample run passed. Run with --force for the full 555,939-row dataset.")
    print(_SEP)


if __name__ == "__main__":
    main()
