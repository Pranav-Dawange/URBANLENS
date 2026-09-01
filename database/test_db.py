"""
UrbanLensAI - Database Pipeline Validation Script
==================================================
Purpose : Validate the full insert pipeline using a 5,000-row sample.
          Does NOT process the full 555,939-row dataset.
Usage   : python database/test_db.py
          (run from the UrbanLensAI/ project root)
"""

import os
import gc
import sqlite3
import datetime
import traceback

import numpy as np
import pandas as pd
import joblib
from sklearn.neighbors import BallTree

# -------------------------------------------------------------
# PATHS  (all relative to UrbanLensAI/ project root)
# -------------------------------------------------------------
CSV_PATH        = os.path.join("data",   "UrbanLensAI_Pune_Dataset_Benchmarked.csv")
MODEL_PATH      = os.path.join("models", "urbanlens_rf_deploy_model.pkl")
EXPLAINER_PATH  = os.path.join("models", "urbanlens_shap_explainer.pkl")
FEAT_COLS_PATH  = os.path.join("models", "urbanlens_feature_cols_final.pkl")
SCHEMA_PATH     = os.path.join("database", "schema.sql")
DB_PATH         = os.path.join("database", "urbanlens_test.db")

# -------------------------------------------------------------
# PIPELINE CONSTANTS  (derived from reverse-engineering)
# -------------------------------------------------------------
SAMPLE_SIZE      = 5_000
RANDOM_STATE     = 42
MODEL_VERSION    = "urbanlens_rf_v1"

# Pune PMC centroid (validated as best dist_from_center origin)
CENTER_LAT       = 18.5204
CENTER_LON       = 73.8567

# Required raw CSV columns
REQUIRED_CSV_COLS = [
    "LST_C", "NDVI", "NDBI", "NDWI",
    "Elevation", "Slope", "Population_corrected",
    "LandCover", "Longitude", "Latitude",
]

# Expected 25 model features in exact order
EXPECTED_FEATURES = [
    "NDVI", "NDBI", "NDWI", "Elevation", "Slope", "Population_corrected",
    "LC_10", "LC_20", "LC_30", "LC_40", "LC_50", "LC_60", "LC_80",
    "NDVI_NDBI_interact", "Built_minus_Green", "Elev_Slope_interact",
    "dist_from_center",
    "NDVI_nbhd16_mean", "NDBI_nbhd16_mean", "NDWI_nbhd16_mean",
    "Population_nbhd16_mean", "NDBI_nbhd16_std",
    "NDBI_wnbhd_mean", "NDVI_wnbhd_mean", "NDWI_wnbhd_mean",
]


# =============================================================
# STEP 1 - Load CSV
# =============================================================
def load_csv(path):
    print(f"\n[1/8] Loading CSV: {path}")
    try:
        df = pd.read_csv(path)
        print(f"      Rows loaded   : {len(df):,}")
        print(f"      Columns found : {list(df.columns)}")

        missing = [c for c in REQUIRED_CSV_COLS if c not in df.columns]
        if missing:
            raise ValueError(f"Missing required CSV columns: {missing}")
        print("      [OK] All required columns present.")
        return df
    except FileNotFoundError:
        raise FileNotFoundError(f"CSV not found at: {path}")


# =============================================================
# STEP 2 - Load model artifacts
# =============================================================
def load_artifacts():
    print(f"\n[2/8] Loading model artifacts...")

    # RF model
    try:
        model = joblib.load(MODEL_PATH)
        print(f"      [OK] RF model loaded  : {type(model).__name__}"
              f"  (n_estimators={model.n_estimators}, "
              f"n_features_in_={model.n_features_in_})")
    except Exception as e:
        raise RuntimeError(f"Failed to load RF model from {MODEL_PATH}: {e}")

    # Feature column list
    try:
        feat_cols = joblib.load(FEAT_COLS_PATH)
        print(f"      [OK] Feature cols loaded: {len(feat_cols)} features")
        if len(feat_cols) != 25:
            raise ValueError(f"Expected 25 feature columns, got {len(feat_cols)}")
        if feat_cols != EXPECTED_FEATURES:
            raise ValueError(
                f"Feature column order mismatch!\n"
                f"  Loaded   : {feat_cols}\n"
                f"  Expected : {EXPECTED_FEATURES}"
            )
        print("      [OK] Feature order matches expected 25-column order.")
    except Exception as e:
        raise RuntimeError(f"Failed to load feature cols from {FEAT_COLS_PATH}: {e}")

    # SHAP explainer (optional - numba version mismatch may prevent loading)
    explainer = None
    try:
        explainer = joblib.load(EXPLAINER_PATH)
        print(f"      [OK] SHAP explainer loaded: {type(explainer).__name__}")
    except Exception as e:
        print(f"      [WARN] SHAP explainer could not be loaded (non-fatal): {e}")
        print("        Explanations table will be skipped in this validation run.")

    return model, feat_cols, explainer


# =============================================================
# STEP 3 - Sample 5,000 rows reproducibly
# =============================================================
def sample_rows(df):
    print(f"\n[3/8] Sampling {SAMPLE_SIZE:,} rows (random_state={RANDOM_STATE})...")
    sample = df.sample(n=SAMPLE_SIZE, random_state=RANDOM_STATE).reset_index(drop=False)
    # 'index' column now holds the original CSV row index (used as location id)
    sample.rename(columns={"index": "csv_row_id"}, inplace=True)
    print(f"      [OK] Sample shape: {sample.shape}")
    print(f"      LST_C range  : {sample['LST_C'].min():.2f} to {sample['LST_C'].max():.2f} degC")
    return sample


# =============================================================
# STEP 4 - Feature engineering (exact pipeline)
# =============================================================
def engineer_features(sample):
    print(f"\n[4/8] Reconstructing feature engineering pipeline...")
    df = sample.copy()

    # 4a. LandCover one-hot encoding
    #     LandCover is float64 in CSV; pd.get_dummies handles it correctly.
    #     Expected columns: LC_10 LC_20 LC_30 LC_40 LC_50 LC_60 LC_80
    lc_dummies = pd.get_dummies(df["LandCover"], prefix="LC").astype(int)
    # Ensure all 7 LC columns exist even if a category is absent in the sample
    for lc_col in ["LC_10", "LC_20", "LC_30", "LC_40", "LC_50", "LC_60", "LC_80"]:
        if lc_col not in lc_dummies.columns:
            lc_dummies[lc_col] = 0
    df = pd.concat([df, lc_dummies], axis=1)
    print(f"      [OK] LandCover OHE    : {[c for c in lc_dummies.columns.tolist()]}")

    # 4b. Interaction features
    df["NDVI_NDBI_interact"]  = df["NDVI"]      * df["NDBI"]
    df["Built_minus_Green"]   = df["NDBI"]      - df["NDVI"]
    df["Elev_Slope_interact"] = df["Elevation"] * df["Slope"]
    print(f"      [OK] Interaction features: NDVI_NDBI_interact, Built_minus_Green, Elev_Slope_interact")

    # 4c. Distance from Pune PMC centroid (Euclidean in degrees)
    df["dist_from_center"] = np.sqrt(
        (df["Latitude"]  - CENTER_LAT) ** 2 +
        (df["Longitude"] - CENTER_LON) ** 2
    )
    print(f"      [OK] dist_from_center  : center=({CENTER_LAT}, {CENTER_LON}), "
          f"range [{df['dist_from_center'].min():.4f}, {df['dist_from_center'].max():.4f}]")

    # 4d. Spatial neighbourhood features via BallTree (Haversine)
    #     Note: BallTree is built on the 5,000-row sample only.
    #     Neighbourhood features are therefore computed within the sample,
    #     which is appropriate for pipeline validation.
    print(f"      Building BallTree on {len(df):,} sample rows (Haversine)...")
    coords_rad = np.radians(df[["Latitude", "Longitude"]].values)
    tree = BallTree(coords_rad, metric="haversine")

    # k=17 query -> take columns [1:] to exclude self (16 true neighbours)
    k_total = min(17, len(df))   # guard for very small datasets
    dists, idx = tree.query(coords_rad, k=k_total)
    neighbors = idx[:, 1:]       # shape (n_sample, 16)
    dists_nbhd = dists[:, 1:]   # shape (n_sample, 16)

    # k=16 unweighted means / std
    ndvi_vals = df["NDVI"].values
    ndbi_vals = df["NDBI"].values
    ndwi_vals = df["NDWI"].values
    pop_vals  = df["Population_corrected"].values

    df["NDVI_nbhd16_mean"]       = ndvi_vals[neighbors].mean(axis=1)
    df["NDBI_nbhd16_mean"]       = ndbi_vals[neighbors].mean(axis=1)
    df["NDWI_nbhd16_mean"]       = ndwi_vals[neighbors].mean(axis=1)
    df["Population_nbhd16_mean"] = pop_vals[neighbors].mean(axis=1)
    df["NDBI_nbhd16_std"]        = ndbi_vals[neighbors].std(axis=1)
    print(f"      [OK] k=16 unweighted neighbourhood features computed.")

    # k=16 inverse-distance-weighted means (wnbhd)
    idists = 1.0 / (dists_nbhd + 1e-9)
    weights = idists / idists.sum(axis=1, keepdims=True)

    df["NDBI_wnbhd_mean"] = (ndbi_vals[neighbors] * weights).sum(axis=1)
    df["NDVI_wnbhd_mean"] = (ndvi_vals[neighbors] * weights).sum(axis=1)
    df["NDWI_wnbhd_mean"] = (ndwi_vals[neighbors] * weights).sum(axis=1)
    print(f"      [OK] k=16 distance-weighted neighbourhood features (wnbhd) computed.")

    # Free BallTree memory
    del tree, coords_rad, dists, idx, neighbors, dists_nbhd, idists, weights
    gc.collect()

    return df


# =============================================================
# STEP 5 - Build and validate the 25-feature matrix
# =============================================================
def build_feature_matrix(df, feat_cols):
    print(f"\n[5/8] Building 25-feature model matrix...")

    missing_feats = [f for f in feat_cols if f not in df.columns]
    if missing_feats:
        raise ValueError(f"Feature engineering incomplete - missing columns: {missing_feats}")

    X = df[feat_cols]

    # Validate shape
    if X.shape[1] != 25:
        raise ValueError(f"Expected 25 columns in feature matrix, got {X.shape[1]}")

    # Validate column order
    if list(X.columns) != feat_cols:
        raise ValueError(
            f"Column order mismatch!\n  Got: {list(X.columns)}\n  Expected: {feat_cols}"
        )

    # Check for NaNs
    nan_counts = X.isnull().sum()
    nan_cols = nan_counts[nan_counts > 0]
    if len(nan_cols) > 0:
        raise ValueError(f"NaN values found in feature matrix:\n{nan_cols}")

    print(f"      [OK] Feature matrix shape : {X.shape}  (rows x features)")
    print(f"      [OK] Column order         : verified (25/25 match)")
    print(f"      [OK] NaN check            : 0 NaN values")
    return X


# =============================================================
# STEP 6 - Generate predictions
# =============================================================
def generate_predictions(model, X, n_expected):
    print(f"\n[6/8] Generating predictions...")
    try:
        preds = model.predict(X)
    except Exception as e:
        raise RuntimeError(f"Model prediction failed: {e}")

    if len(preds) != n_expected:
        raise ValueError(
            f"Prediction count mismatch: expected {n_expected}, got {len(preds)}"
        )
    print(f"      [OK] Predictions generated : {len(preds):,}")
    print(f"      [OK] Predicted LST range   : {preds.min():.2f} to {preds.max():.2f} degC")
    print(f"      [OK] First 5 predictions   : {np.round(preds[:5], 2).tolist()}")
    return preds


# =============================================================
# STEP 7 - Initialise SQLite database from schema.sql
# =============================================================
def init_database(db_path, schema_path):
    print(f"\n[7/8] Initialising database: {db_path}")

    # Remove existing test DB so each run starts fresh
    if os.path.exists(db_path):
        os.remove(db_path)
        print(f"      Existing test DB removed (fresh run).")

    try:
        schema_sql = open(schema_path, "r", encoding="utf-8").read()
    except FileNotFoundError:
        raise FileNotFoundError(f"Schema file not found at: {schema_path}")

    with sqlite3.connect(db_path) as con:
        con.executescript(schema_sql)
        con.execute("PRAGMA foreign_keys = ON")
        con.commit()

    print(f"      [OK] Schema applied successfully.")
    print(f"      [OK] Tables created: locations, predictions, explanations, simulations, hotspots")


# =============================================================
# STEP 8 - Insert data and verify
# =============================================================
def insert_and_verify(db_path, sample_df, preds):
    print(f"\n[8/8] Inserting data into SQLite...")
    now = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")

    # -- Build location rows --
    # Use csv_row_id as the explicit location id for traceability
    location_rows = [
        (
            int(row["csv_row_id"]),          # id
            float(row["Longitude"]),          # longitude
            float(row["Latitude"]),           # latitude
            float(row["NDVI"]),               # ndvi
            float(row["NDBI"]),               # ndbi
            float(row["NDWI"]),               # ndwi
            float(row["Elevation"]),          # elevation
            float(row["Slope"]),              # slope
            float(row["Population_corrected"]),  # population
            int(row["LandCover"]),            # landcover
            float(row["LST_C"]),              # actual_lst
        )
        for _, row in sample_df.iterrows()
    ]

    # -- Build prediction rows --
    prediction_rows = [
        (
            int(sample_df.iloc[i]["csv_row_id"]),  # location_id
            float(preds[i]),                        # predicted_lst
            MODEL_VERSION,                          # model_version
            now,                                    # created_at
        )
        for i in range(len(preds))
    ]

    # -- Insert via context manager + executemany --
    with sqlite3.connect(db_path) as con:
        con.execute("PRAGMA foreign_keys = ON")

        # locations
        con.executemany(
            """
            INSERT INTO locations
                (id, longitude, latitude, ndvi, ndbi, ndwi,
                 elevation, slope, population, landcover, actual_lst)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            location_rows,
        )
        print(f"      [OK] locations  : {len(location_rows):,} rows inserted via executemany()")

        # predictions
        con.executemany(
            """
            INSERT INTO predictions
                (location_id, predicted_lst, model_version, created_at)
            VALUES (?, ?, ?, ?)
            """,
            prediction_rows,
        )
        print(f"      [OK] predictions: {len(prediction_rows):,} rows inserted via executemany()")

        con.commit()

        # -- Verify row counts --
        loc_count  = con.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
        pred_count = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]

        if loc_count != SAMPLE_SIZE:
            raise AssertionError(
                f"Location count mismatch: expected {SAMPLE_SIZE}, found {loc_count}"
            )
        if pred_count != SAMPLE_SIZE:
            raise AssertionError(
                f"Prediction count mismatch: expected {SAMPLE_SIZE}, found {pred_count}"
            )

        # Spot-check: fetch first 5 predictions joined with location
        spot = con.execute(
            """
            SELECT l.id, l.longitude, l.latitude, l.actual_lst,
                   p.predicted_lst, p.model_version
            FROM   predictions p
            JOIN   locations   l ON l.id = p.location_id
            ORDER  BY l.id
            LIMIT  5
            """
        ).fetchall()

    return loc_count, pred_count, spot


# =============================================================
# MAIN
# =============================================================
def main():
    print("-" * 65)
    print("  UrbanLensAI - Database Pipeline Validation (5,000-row sample)")
    print("-" * 65)

    status = "FAILURE"
    loc_count = pred_count = 0

    try:
        # Step 1 - Load CSV
        df_full = load_csv(CSV_PATH)

        # Step 2 - Load artifacts
        model, feat_cols, explainer = load_artifacts()

        # Step 3 - Sample
        sample_df = sample_rows(df_full)
        del df_full
        gc.collect()

        # Step 4 - Feature engineering
        sample_fe = engineer_features(sample_df)

        # Step 5 - Feature matrix
        X = build_feature_matrix(sample_fe, feat_cols)

        # Step 6 - Predictions
        preds = generate_predictions(model, X, SAMPLE_SIZE)
        del model, X
        gc.collect()

        # Step 7 - Init DB
        init_database(DB_PATH, SCHEMA_PATH)

        # Step 8 - Insert and verify
        loc_count, pred_count, spot = insert_and_verify(DB_PATH, sample_fe, preds)

        status = "SUCCESS"

    except Exception as exc:
        print(f"\n{'=' * 65}")
        print(f"  ERROR: {exc}")
        print(f"{'=' * 65}")
        traceback.print_exc()

    # -- Final report --
    print(f"\n{'=' * 65}")
    print(f"  VALIDATION REPORT")
    print(f"{'=' * 65}")
    print(f"  Sample size              : {SAMPLE_SIZE:,}")
    print(f"  Locations inserted       : {loc_count:,}")
    print(f"  Predictions inserted     : {pred_count:,}")
    print(f"  Database path            : {os.path.abspath(DB_PATH)}")

    if status == "SUCCESS":
        print(f"\n  First 5 predictions (location_id | actual_lst | predicted_lst):")
        for row in spot:
            loc_id, lon, lat, actual, predicted, mv = row
            print(f"    loc_id={loc_id:6d}  actual={actual:.2f}C  predicted={predicted:.2f}C  delta={predicted - actual:+.2f}C")

    print(f"\n  STATUS: {status}")
    print("-" * 65)
    return status == "SUCCESS"


if __name__ == "__main__":
    success = main()
    raise SystemExit(0 if success else 1)
