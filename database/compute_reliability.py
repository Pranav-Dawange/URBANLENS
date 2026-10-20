"""
database/compute_reliability.py
===============================
Compute Model Reliability Map Data for UrbanLensAI.

This script executes Phase 1 of the Model Reliability Map:
  1. Loads 555,939 Pune benchmarked locations and builds the exact 25-feature matrix
     using the existing feature pipeline in database/populate_db.py.
  2. Creates a 15x15 spatial block grid (block_id = lon_block + "_" + lat_block).
  3. Executes 5-fold spatial cross-validation (GroupKFold grouped by block_id)
     using the production RF configuration:
       n_estimators=100, max_depth=15, min_samples_leaf=5, max_features=0.6, random_state=42
  4. Predicts held-out pixels and computes per-tree standard deviation (oof_std)
     in memory-safe chunks of ~50,000 rows.
  5. Computes honest out-of-sample validation metrics:
       - OOF RMSE, MAE, % within +-1 degC and +-2 degC
       - Spearman correlation between oof_std and |oof_residual|
       - Mean |residual| across oof_std tertiles (rising from High to Low confidence)
  6. Defines confidence_class thresholds (High / Medium / Low) and saves to JSON.
  7. Performs spatial join with 15 PMC administrative wards to aggregate ward-level
     reliability metrics (mean_abs_error, mean_uncertainty, reliability_class).
  8. Aggregates pixels into ~150m grid cells for high-speed map serving.
  9. Upserts to Supabase if tables exist, or saves complete local fallbacks.

Usage:
------
    python database/compute_reliability.py
    python database/compute_reliability.py --sample 5000   # Quick smoke test
    python database/compute_reliability.py --skip-supabase # Local metrics only
"""

import argparse
import datetime
import gc
import json
import math
import os
import re
import sys
import time
import warnings
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import GroupKFold
from shapely.geometry import shape, Point
from shapely.prepared import prep
from dotenv import load_dotenv

# Ensure project root is in path
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from database.populate_db import (
    CSV_PATH,
    EXPECTED_FEATURES,
    phase1_load_and_engineer,
    phase2_neighbourhood_features,
)

load_dotenv(os.path.join(_ROOT, ".env"))

DATA_DIR = os.path.join(_ROOT, "data")
GEOJSON_PATH = os.path.join(DATA_DIR, "pune-admin-wards.geojson")
THRESHOLDS_PATH = os.path.join(DATA_DIR, "reliability_thresholds.json")
SUMMARY_PATH = os.path.join(DATA_DIR, "reliability_summary.json")
WARD_RELIABILITY_PATH = os.path.join(DATA_DIR, "ward_reliability.json")
CELLS_JSON_PATH = os.path.join(DATA_DIR, "reliability_cells_150m.json")
CELLS_PARQUET_PATH = os.path.join(DATA_DIR, "reliability_cells_150m.parquet")
PREDICTIONS_PARQUET_PATH = os.path.join(DATA_DIR, "reliability_predictions.parquet")
CACHED_FEATURES_PATH = os.path.join(DATA_DIR, "reliability_engineered_features.parquet")


def parse_args():
    parser = argparse.ArgumentParser(description="Compute Model Reliability Map Data")
    parser.add_argument("--sample", type=int, default=0, help="Run on first N sample rows for testing")
    parser.add_argument("--skip-supabase", action="store_true", help="Skip remote Supabase upserts")
    parser.add_argument("--use-cached-features", action="store_true", help="Reuse cached feature matrix if exists")
    parser.add_argument("--force-recompute", action="store_true", help="Recompute from scratch")
    return parser.parse_args()


def get_spatial_blocks(df: pd.DataFrame, n_bins: int = 15) -> pd.Series:
    """
    Assign each pixel to a 15x15 spatial block based on Longitude and Latitude.
    Matches the original train/test split scheme.
    """
    lon_bins = pd.cut(df["Longitude"], bins=n_bins, labels=False)
    lat_bins = pd.cut(df["Latitude"], bins=n_bins, labels=False)
    return lon_bins.astype(str) + "_" + lat_bins.astype(str)


def compute_chunked_tree_predictions(
    rf: RandomForestRegressor,
    X_val: np.ndarray,
    chunk_size: int = 50_000,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Compute mean prediction and per-tree standard deviation in chunks
    to avoid memory spikes.
    """
    n_val = len(X_val)
    preds = np.empty(n_val, dtype=np.float32)
    stds = np.empty(n_val, dtype=np.float32)

    for s in range(0, n_val, chunk_size):
        e = min(s + chunk_size, n_val)
        X_chunk = X_val[s:e]

        # Shape: (n_estimators, chunk_size)
        tree_preds = np.array(
            [tree.predict(X_chunk) for tree in rf.estimators_],
            dtype=np.float32,
        )

        preds[s:e] = np.mean(tree_preds, axis=0)
        stds[s:e] = np.std(tree_preds, axis=0, ddof=0)

        del tree_preds, X_chunk
        gc.collect()

    return preds, stds


def assign_points_to_wards(
    df: pd.DataFrame,
    geojson_path: str,
) -> pd.Series:
    """
    Assign each pixel coordinate to a PMC administrative ward using Shapely.
    Returns Series with ward_id or None if outside wards.
    """
    print("\nAssigning pixels to 15 PMC wards using spatial join...")
    if not os.path.exists(geojson_path):
        print(f"Warning: GeoJSON not found at {geojson_path}. Ward join skipped.")
        return pd.Series([None] * len(df), index=df.index)

    with open(geojson_path, "r", encoding="utf-8") as f:
        gj = json.load(f)

    def _slugify(name: str) -> str:
        slug = name.lower()
        slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
        return slug

    wards = []
    for feat in gj["features"]:
        name = feat["properties"].get("name", "")
        ward_id = _slugify(name)
        geom = shape(feat["geometry"])
        minx, miny, maxx, maxy = geom.bounds
        wards.append({
            "ward_id": ward_id,
            "ward_name": name,
            "geom": geom,
            "prep_geom": prep(geom),
            "bounds": (minx, miny, maxx, maxy),
        })

    lats = df["Latitude"].values
    lons = df["Longitude"].values
    ward_assignments = [None] * len(df)

    t0 = time.time()
    # Check each ward polygon against bounding box filtered points
    for w in wards:
        minx, miny, maxx, maxy = w["bounds"]
        mask = (lons >= minx) & (lons <= maxx) & (lats >= miny) & (lats <= maxy)
        candidate_indices = np.where(mask)[0]

        prep_geom = w["prep_geom"]
        w_id = w["ward_id"]

        for idx in candidate_indices:
            if ward_assignments[idx] is None:
                if prep_geom.contains(Point(lons[idx], lats[idx])):
                    ward_assignments[idx] = w_id

    assigned_count = sum(1 for w in ward_assignments if w is not None)
    pct = (assigned_count / len(df)) * 100.0
    print(f"  Assigned {assigned_count:,}/{len(df):,} pixels ({pct:.1f}%) to 15 PMC wards in {time.time()-t0:.1f}s.")
    return pd.Series(ward_assignments, index=df.index)


def aggregate_grid_cells(
    df: pd.DataFrame,
    cell_meters: float = 150.0,
) -> pd.DataFrame:
    """
    Aggregate pixels into ~150m grid cells for responsive map rendering.
    Pune latitude ~18.52 deg N:
      1 deg lat ~= 111,000 m  -> 150m ~= 0.001351 deg
      1 deg lon ~= 105,250 m  -> 150m ~= 0.001425 deg
    """
    print(f"\nAggregating pixels into ~{cell_meters:.0f}m grid cells...")
    t0 = time.time()
    lat_step = cell_meters / 111_000.0
    lon_step = cell_meters / 105_250.0

    # Grid cell coordinates (quantized)
    cell_lats = (np.round(df["Latitude"].values / lat_step) * lat_step).astype(np.float32)
    cell_lons = (np.round(df["Longitude"].values / lon_step) * lon_step).astype(np.float32)

    temp_df = pd.DataFrame({
        "cell_lat": cell_lats,
        "cell_lon": cell_lons,
        "oof_residual": df["oof_residual"].values,
        "abs_residual": np.abs(df["oof_residual"].values),
        "oof_std": df["oof_std"].values,
    })

    grouped = temp_df.groupby(["cell_lat", "cell_lon"]).agg(
        mean_residual=("oof_residual", "mean"),
        mean_abs_error=("abs_residual", "mean"),
        mean_std=("oof_std", "mean"),
        pixel_count=("oof_residual", "count"),
    ).reset_index()

    # Round floats for JSON size efficiency
    grouped["cell_lat"] = grouped["cell_lat"].round(5)
    grouped["cell_lon"] = grouped["cell_lon"].round(5)
    grouped["mean_residual"] = grouped["mean_residual"].round(3)
    grouped["mean_abs_error"] = grouped["mean_abs_error"].round(3)
    grouped["mean_std"] = grouped["mean_std"].round(3)

    print(f"  Aggregated {len(df):,} pixels into {len(grouped):,} cells in {time.time()-t0:.1f}s.")
    return grouped


def main():
    args = parse_args()
    print("=" * 70)
    print("UrbanLensAI - Model Reliability Map: Spatial Cross-Validation Pipeline")
    print("=" * 70)

    # -------------------------------------------------------------------------
    # 1. Feature Matrix Construction
    # -------------------------------------------------------------------------
    feature_cache_valid = (
        args.use_cached_features
        and not args.force_recompute
        and os.path.exists(CACHED_FEATURES_PATH)
        and args.sample == 0
    )

    if feature_cache_valid:
        print(f"\n[Step 1] Loading cached feature matrix from: {CACHED_FEATURES_PATH}")
        df = pd.read_parquet(CACHED_FEATURES_PATH)
    else:
        print("\n[Step 1] Rebuilding 25-feature matrix using production pipeline...")
        df = phase1_load_and_engineer(CSV_PATH, sample_n=args.sample)
        df = phase2_neighbourhood_features(df)
        if args.sample == 0:
            os.makedirs(DATA_DIR, exist_ok=True)
            try:
                df.to_parquet(CACHED_FEATURES_PATH, index=False)
                print(f"  Saved engineered feature matrix cache -> {CACHED_FEATURES_PATH}")
            except Exception as e:
                print(f"  Cache save skipped: {e}")

    # Ensure location id
    if "id" not in df.columns:
        df["id"] = df.index.values.astype(np.int64)

    # -------------------------------------------------------------------------
    # 2. Spatial Block Grid Construction
    # -------------------------------------------------------------------------
    print("\n[Step 2] Defining 15x15 spatial blocks...")
    df["block_id"] = get_spatial_blocks(df, n_bins=15)
    n_blocks = df["block_id"].nunique()
    print(f"  Created {n_blocks} spatial blocks across Pune geography.")

    # -------------------------------------------------------------------------
    # 3. 5-Fold Spatial Block Cross-Validation
    # -------------------------------------------------------------------------
    print("\n[Step 3] Initializing 5-Fold GroupKFold Cross-Validation...")
    X = df[EXPECTED_FEATURES].values.astype(np.float32)
    y = df["LST_C"].values.astype(np.float32)
    groups = df["block_id"].values

    oof_preds = np.zeros(len(df), dtype=np.float32)
    oof_stds = np.zeros(len(df), dtype=np.float32)

    gkf = GroupKFold(n_splits=5)
    fold_times = []

    for fold, (train_idx, val_idx) in enumerate(gkf.split(X, y, groups), start=1):
        print(f"\n--- Fold {fold}/5: {len(train_idx):,} train pixels | {len(val_idx):,} val pixels ---")
        t_fold_start = time.time()

        X_train, y_train = X[train_idx], y[train_idx]
        X_val = X[val_idx]

        # Production RF config (deployment model)
        rf = RandomForestRegressor(
            n_estimators=100,
            max_depth=15,
            min_samples_leaf=5,
            max_features=0.6,
            random_state=42,
            n_jobs=2,
        )

        print("  Fitting Random Forest (n_estimators=100, max_depth=15, max_features=0.6, n_jobs=2)...")
        rf.fit(X_train, y_train)

        print("  Predicting & computing per-tree std on held-out fold in chunks of 50k...")
        val_preds, val_stds = compute_chunked_tree_predictions(rf, X_val, chunk_size=50_000)
        oof_preds[val_idx] = val_preds
        oof_stds[val_idx] = val_stds

        fold_rmse = np.sqrt(np.mean((y[val_idx] - val_preds) ** 2))
        fold_mae = np.mean(np.abs(y[val_idx] - val_preds))
        fold_elapsed = time.time() - t_fold_start
        fold_times.append(fold_elapsed)
        print(f"  Fold {fold} finished in {fold_elapsed:.1f}s | Val RMSE: {fold_rmse:.3f}°C | Val MAE: {fold_mae:.3f}°C")

        # Free fold model immediately to protect free-tier RAM
        del rf, X_train, y_train, X_val, val_preds, val_stds
        gc.collect()

    print(f"\nAll 5 folds complete in {sum(fold_times)/60:.2f} min (avg {np.mean(fold_times):.1f}s per fold).")

    # -------------------------------------------------------------------------
    # 4. Out-of-Sample Metrics & Validation Analysis
    # -------------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("[Step 4] Computing Out-of-Sample Validation Metrics & Confidence Bounds")
    print("=" * 70)

    oof_residuals = y - oof_preds  # actual_lst - predicted_lst
    abs_residuals = np.abs(oof_residuals)

    oof_rmse = float(np.sqrt(np.mean(oof_residuals ** 2)))
    oof_mae = float(np.mean(abs_residuals))
    pct_within_1c = float(np.mean(abs_residuals <= 1.0) * 100.0)
    pct_within_2c = float(np.mean(abs_residuals <= 2.0) * 100.0)

    # Spearman rank correlation between tree uncertainty (oof_std) and actual error (|residual|)
    spearman_res = stats.spearmanr(oof_stds, abs_residuals)
    spearman_corr = float(spearman_res.statistic if hasattr(spearman_res, "statistic") else spearman_res[0])
    spearman_pvalue = float(spearman_res.pvalue if hasattr(spearman_res, "pvalue") else spearman_res[1])

    # Tertile boundaries for confidence classes
    t1 = float(np.percentile(oof_stds, 33.3333))
    t2 = float(np.percentile(oof_stds, 66.6667))

    high_mask = oof_stds <= t1
    med_mask = (oof_stds > t1) & (oof_stds <= t2)
    low_mask = oof_stds > t2

    tertiles = [
        {
            "class": "High",
            "threshold_label": f"std <= {t1:.2f}°C",
            "min_std": float(np.min(oof_stds)),
            "max_std": t1,
            "mean_std": float(np.mean(oof_stds[high_mask])),
            "mean_abs_error": float(np.mean(abs_residuals[high_mask])),
            "pixel_count": int(np.sum(high_mask)),
            "pct_pixels": float(np.mean(high_mask) * 100.0),
        },
        {
            "class": "Medium",
            "threshold_label": f"{t1:.2f}°C < std <= {t2:.2f}°C",
            "min_std": t1,
            "max_std": t2,
            "mean_std": float(np.mean(oof_stds[med_mask])),
            "mean_abs_error": float(np.mean(abs_residuals[med_mask])),
            "pixel_count": int(np.sum(med_mask)),
            "pct_pixels": float(np.mean(med_mask) * 100.0),
        },
        {
            "class": "Low",
            "threshold_label": f"std > {t2:.2f}°C",
            "min_std": t2,
            "max_std": float(np.max(oof_stds)),
            "mean_std": float(np.mean(oof_stds[low_mask])),
            "mean_abs_error": float(np.mean(abs_residuals[low_mask])),
            "pixel_count": int(np.sum(low_mask)),
            "pct_pixels": float(np.mean(low_mask) * 100.0),
        },
    ]

    # Assign confidence class per pixel
    confidence_classes = np.empty(len(df), dtype=object)
    confidence_classes[high_mask] = "High"
    confidence_classes[med_mask] = "Medium"
    confidence_classes[low_mask] = "Low"

    df["oof_pred"] = oof_preds
    df["oof_residual"] = oof_residuals
    df["oof_std"] = oof_stds
    df["confidence_class"] = confidence_classes

    # Print summary metrics to console
    print(f"\n>>> OUT-OF-SAMPLE VALIDATION RESULTS <<<")
    print(f"Total Evaluated Pixels : {len(df):,}")
    print(f"Honest OOF RMSE        : {oof_rmse:.3f}°C (Benchmark Target: ~1.5 - 1.7°C)")
    print(f"Honest OOF MAE         : {oof_mae:.3f}°C")
    print(f"Pixels within ±1.0°C   : {pct_within_1c:.1f}%")
    print(f"Pixels within ±2.0°C   : {pct_within_2c:.1f}%")
    print(f"Spearman Correlation   : r = {spearman_corr:.3f} (p = {spearman_pvalue:.2e})")
    print("\n>>> CONFIDENCE TERTILE TABLE <<<")
    print(f"{'Class':<8} | {'Uncertainty Range':<18} | {'Mean Uncertainty':<18} | {'Mean |Error|':<14} | {'Pixel Count'}")
    print("-" * 75)
    for t in tertiles:
        print(f"{t['class']:<8} | {t['threshold_label']:<18} | {t['mean_std']:>7.3f}°C          | {t['mean_abs_error']:>7.3f}°C    | {t['pixel_count']:,} ({t['pct_pixels']:.1f}%)")

    # Save thresholds and summary JSONs
    thresholds_dict = {
        "metric": "oof_std",
        "unit": "degC",
        "high_threshold": t1,
        "medium_threshold": t2,
        "min_std": float(np.min(oof_stds)),
        "max_std": float(np.max(oof_stds)),
        "mean_std": float(np.mean(oof_stds)),
        "median_std": float(np.median(oof_stds)),
    }
    with open(THRESHOLDS_PATH, "w", encoding="utf-8") as f:
        json.dump(thresholds_dict, f, indent=2)
    print(f"\n[Saved] Thresholds -> {THRESHOLDS_PATH}")

    summary_dict = {
        "dataset_total_pixels": len(df),
        "oof_rmse": round(oof_rmse, 3),
        "oof_mae": round(oof_mae, 3),
        "pct_within_1c": round(pct_within_1c, 1),
        "pct_within_2c": round(pct_within_2c, 1),
        "spearman_correlation": round(spearman_corr, 3),
        "spearman_pvalue": spearman_pvalue,
        "confidence_thresholds": thresholds_dict,
        "tertiles": tertiles,
        "model_config": {
            "model_type": "RandomForestRegressor",
            "n_estimators": 100,
            "max_depth": 15,
            "min_samples_leaf": 5,
            "max_features": 0.6,
            "random_state": 42,
            "cv_strategy": "5-Fold Spatial Block Cross-Validation (15x15 grid)",
        },
        "computed_at": datetime.datetime.utcnow().isoformat() + "Z",
    }
    with open(SUMMARY_PATH, "w", encoding="utf-8") as f:
        json.dump(summary_dict, f, indent=2)
    print(f"[Saved] Summary -> {SUMMARY_PATH}")

    # -------------------------------------------------------------------------
    # 5. Ward-Level Aggregates
    # -------------------------------------------------------------------------
    print("\n[Step 5] Computing Ward-Level Reliability Aggregates...")
    df["ward_id"] = assign_points_to_wards(df, GEOJSON_PATH)

    ward_records = []
    unique_wards = [w for w in df["ward_id"].unique() if w is not None]

    for wid in sorted(unique_wards):
        w_df = df[df["ward_id"] == wid]
        w_mae = float(np.mean(np.abs(w_df["oof_residual"])))
        w_uncertainty = float(np.mean(w_df["oof_std"]))

        if w_uncertainty <= t1:
            w_class = "High"
        elif w_uncertainty <= t2:
            w_class = "Medium"
        else:
            w_class = "Low"

        ward_records.append({
            "ward_id": wid,
            "pixel_count": int(len(w_df)),
            "mean_abs_error": round(w_mae, 3),
            "mean_uncertainty": round(w_uncertainty, 3),
            "reliability_class": w_class,
        })

    with open(WARD_RELIABILITY_PATH, "w", encoding="utf-8") as f:
        json.dump(ward_records, f, indent=2)
    print(f"[Saved] Ward Reliability -> {WARD_RELIABILITY_PATH} ({len(ward_records)} wards)")

    # -------------------------------------------------------------------------
    # 6. Grid Cell Aggregations (~150m cells for map)
    # -------------------------------------------------------------------------
    print("\n[Step 6] Pre-computing 150m Aggregated Map Cells...")
    cells_df = aggregate_grid_cells(df, cell_meters=150.0)

    # Assign confidence class to aggregated cells based on mean_std
    cell_classes = np.empty(len(cells_df), dtype=object)
    cell_classes[cells_df["mean_std"] <= t1] = "High"
    cell_classes[(cells_df["mean_std"] > t1) & (cells_df["mean_std"] <= t2)] = "Medium"
    cell_classes[cells_df["mean_std"] > t2] = "Low"
    cells_df["confidence_class"] = cell_classes

    # Save cells as parquet and json
    cells_df.to_parquet(CELLS_PARQUET_PATH, index=False)
    # Save compact JSON for frontend/fast API delivery
    cells_dict = cells_df.to_dict(orient="records")
    with open(CELLS_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(cells_dict, f)
    print(f"[Saved] Map Cells -> {CELLS_PARQUET_PATH} and {CELLS_JSON_PATH}")

    # Save pixel predictions parquet
    pixel_cols = ["id", "Longitude", "Latitude", "LST_C", "oof_pred", "oof_residual", "oof_std", "confidence_class"]
    df[pixel_cols].to_parquet(PREDICTIONS_PARQUET_PATH, index=False)
    print(f"[Saved] Full Pixel Predictions -> {PREDICTIONS_PARQUET_PATH}")

    # -------------------------------------------------------------------------
    # 7. Supabase Upload (Optional / Conditional)
    # -------------------------------------------------------------------------
    if not args.skip_supabase:
        print("\n[Step 7] Connecting to Supabase for Table Sync...")
        url = os.environ.get("SUPABASE_URL", "")
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
        if not url or not key:
            print("  SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY not configured. Skipping remote upload.")
        else:
            try:
                from supabase import create_client
                sb = create_client(url, key)

                # Check if reliability table exists
                try:
                    test_resp = sb.table("reliability").select("location_id").limit(1).execute()
                    print("  'reliability' table found in Supabase! Upserting pixel data...")
                    batch_size = 2000
                    n_batches = math.ceil(len(df) / batch_size)
                    t_up = time.time()
                    for bi in range(n_batches):
                        s = bi * batch_size
                        e = min(s + batch_size, len(df))
                        batch_rows = [
                            {
                                "location_id": int(df["id"].iat[i]),
                                "oof_pred": float(df["oof_pred"].iat[i]),
                                "oof_residual": float(df["oof_residual"].iat[i]),
                                "oof_std": float(df["oof_std"].iat[i]),
                                "confidence_class": str(df["confidence_class"].iat[i]),
                            }
                            for i in range(s, e)
                        ]
                        sb.table("reliability").upsert(batch_rows).execute()
                        if (bi + 1) % 25 == 0 or bi == n_batches - 1:
                            print(f"    Batch {bi+1}/{n_batches} upserted ({e:,}/{len(df):,} rows)...")
                    print(f"  All {len(df):,} rows upserted to 'reliability' in {time.time()-t_up:.1f}s.")
                except Exception as err:
                    print(f"  Supabase 'reliability' table not accessible or does not exist yet.")
                    print(f"  (Note: run the manual SQL in the Supabase SQL Editor if not done yet.)")
                    print(f"  Details: {err}")

                # Update ward_summary table with reliability fields
                try:
                    print("  Updating ward_summary with reliability metrics...")
                    for wr in ward_records:
                        sb.table("ward_summary").update({
                            "mean_abs_error": wr["mean_abs_error"],
                            "mean_uncertainty": wr["mean_uncertainty"],
                            "reliability_class": wr["reliability_class"],
                        }).eq("ward_id", wr["ward_id"]).execute()
                    print("  ward_summary updated successfully in Supabase.")
                except Exception as w_err:
                    print(f"  ward_summary update skipped (columns may need to be added): {w_err}")

            except Exception as e:
                print(f"  Supabase sync encounter: {e}")

    print("\n" + "=" * 70)
    print("Phase 1 Complete! Review the validation numbers before Phase 2.")
    print("=" * 70)


if __name__ == "__main__":
    main()
