"""
database/build_ward_summary.py
==============================
One-time (or on-demand) data pipeline script that:

  1. Loads the PMC administrative ward boundaries from a local GeoJSON file
     (data/pune-admin-wards.geojson).
  2. Fetches all 555,939 rows from the Supabase 'locations' and 'predictions'
     tables in batched pages (Supabase REST: 1,000 rows/request maximum).
  3. Performs a spatial join (GeoPandas, predicate="within") to assign every
     pixel location to the ward polygon that contains it.
  4. Computes per-ward aggregates:
       mean_predicted_lst, max_predicted_lst,
       mean_ndvi, mean_ndbi, mean_population, pixel_count
  5. Computes a transparent "environmental heat-vulnerability priority score":
       priority_score = 0.40 * norm(mean_predicted_lst)
                      + 0.35 * norm(1 - mean_ndvi)
                      + 0.25 * norm(mean_population)
     where norm() = min-max normalisation across all wards.
  6. Upserts results into the Supabase 'ward_summary' table.

Ward boundary source
--------------------
DataMeet Pune Wards (github.com/datameet/Pune_wards),
file GeoData/pune-admin-wards.geojson — 15 PMC administrative wards.
The GeoJSON is committed locally to data/pune-admin-wards.geojson for
reproducibility.

Score limitations
-----------------
The priority score reflects ONLY environmental heat, vegetation cover, and
population exposure. It does NOT incorporate infrastructure, road quality,
or other development indicators, as that data was not available.

Usage
-----
  # From the project root directory:
  python database/build_ward_summary.py

  # For a dry-run (no Supabase writes):
  python database/build_ward_summary.py --dry-run

Dependencies: geopandas, shapely, pandas, numpy, supabase, python-dotenv
"""

import argparse
import datetime
import math
import os
import re
import sys
import time

import numpy as np
import pandas as pd

# Ensure project root is on the path so dotenv and supabase work the same way
# as in db_utils.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
from supabase import create_client, Client

# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────

# Path to local GeoJSON copy (relative to project root)
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEOJSON_PATH = os.path.join(_ROOT, "data", "pune-admin-wards.geojson")

# Supabase batch size — max rows per REST page (free-tier limit: 1,000)
BATCH_SIZE = 1000

# Low-confidence threshold: wards with fewer than this many pixels are flagged
LOW_CONFIDENCE_THRESHOLD = 50

# Priority score weights (must sum to 1.0)
W_LST  = 0.40   # Weight for mean predicted LST
W_VEG  = 0.35   # Weight for vegetation deficit (1 - mean_ndvi)
W_POP  = 0.25   # Weight for mean population

# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _make_ward_id(ward_name: str) -> str:
    """Convert ward name to a URL-safe, lowercase slug used as ward_id."""
    slug = ward_name.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    return slug


def _minmax_norm(series: pd.Series) -> pd.Series:
    """Min-max normalise a pandas Series. Returns 0.0 if all values are equal."""
    lo, hi = series.min(), series.max()
    if math.isclose(lo, hi, rel_tol=1e-9):
        return pd.Series(0.0, index=series.index)
    return (series - lo) / (hi - lo)


def _fetch_all_rows(supabase: Client, table: str, columns: str) -> list[dict]:
    """
    Page through all rows in a Supabase table using .range() to bypass the
    default 1,000-row REST limit.

    Parameters
    ----------
    supabase : supabase.Client
    table    : str   — table name
    columns  : str   — comma-separated column names to SELECT

    Returns
    -------
    list of dict — all rows, in order of insertion (no guaranteed sort)
    """
    all_rows: list[dict] = []
    offset = 0
    while True:
        resp = (
            supabase.table(table)
            .select(columns)
            .range(offset, offset + BATCH_SIZE - 1)
            .execute()
        )
        batch = resp.data or []
        all_rows.extend(batch)
        print(
            f"  [{table}] fetched {len(all_rows):,} rows "
            f"(batch size {len(batch)})"
        )
        if len(batch) < BATCH_SIZE:
            break  # last page
        offset += BATCH_SIZE
    return all_rows


# ─────────────────────────────────────────────────────────────────────────────
# Main pipeline
# ─────────────────────────────────────────────────────────────────────────────

def build_ward_summary(dry_run: bool = False) -> pd.DataFrame:
    """
    Run the full ward-summary pipeline and return the result DataFrame.
    If dry_run=True, skip the Supabase upsert.

    Returns
    -------
    pd.DataFrame — one row per ward, with all aggregate columns.
    """
    # ------------------------------------------------------------------
    # Step 0: Lazy imports (geopandas/shapely only needed in this script)
    # ------------------------------------------------------------------
    try:
        import geopandas as gpd
        from shapely.geometry import Point
    except ImportError:
        sys.exit(
            "ERROR: geopandas / shapely not installed.\n"
            "Run:  pip install geopandas shapely"
        )

    # ------------------------------------------------------------------
    # Step 1: Load ward boundaries
    # ------------------------------------------------------------------
    print(f"\n[1/6] Loading ward boundaries from: {GEOJSON_PATH}")
    if not os.path.isfile(GEOJSON_PATH):
        sys.exit(
            f"ERROR: GeoJSON not found at {GEOJSON_PATH}\n"
            "Ensure data/pune-admin-wards.geojson exists in the project root."
        )
    wards_gdf = gpd.read_file(GEOJSON_PATH)
    wards_gdf = wards_gdf[["name", "geometry"]].copy()
    wards_gdf["ward_id"]   = wards_gdf["name"].apply(_make_ward_id)
    wards_gdf["ward_name"] = wards_gdf["name"]
    wards_gdf = wards_gdf.set_crs("EPSG:4326")
    print(f"  Loaded {len(wards_gdf)} wards")
    for _, row in wards_gdf.iterrows():
        print(f"    {row['ward_id']}")

    # ------------------------------------------------------------------
    # Step 2: Connect to Supabase
    # ------------------------------------------------------------------
    print("\n[2/6] Connecting to Supabase...")
    load_dotenv(dotenv_path=os.path.join(_ROOT, ".env"))
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        sys.exit(
            "ERROR: SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY not set in .env"
        )
    supabase: Client = create_client(url, key)
    print("  Connected.")

    # ------------------------------------------------------------------
    # Step 3: Fetch all locations rows (id, longitude, latitude, ndvi, ndbi,
    #         population) — we don't need elevation/slope/etc for aggregation.
    # ------------------------------------------------------------------
    print("\n[3/6] Fetching locations from Supabase...")
    t0 = time.time()
    loc_rows = _fetch_all_rows(
        supabase,
        table="locations",
        columns="id, longitude, latitude, ndvi, ndbi, population",
    )
    print(f"  Total locations fetched: {len(loc_rows):,} in {time.time()-t0:.1f}s")

    # ------------------------------------------------------------------
    # Step 4: Fetch all predictions rows (location_id, predicted_lst)
    # ------------------------------------------------------------------
    print("\n[4/6] Fetching predictions from Supabase...")
    t0 = time.time()
    pred_rows = _fetch_all_rows(
        supabase,
        table="predictions",
        columns="location_id, predicted_lst",
    )
    print(f"  Total predictions fetched: {len(pred_rows):,} in {time.time()-t0:.1f}s")

    # ------------------------------------------------------------------
    # Step 5: Spatial join — assign each pixel to its ward
    # ------------------------------------------------------------------
    print("\n[5/6] Building DataFrames and running spatial join...")
    t0 = time.time()

    # Build locations DataFrame
    loc_df = pd.DataFrame(loc_rows)
    loc_df = loc_df.rename(columns={"id": "location_id"})

    # Build predictions DataFrame and merge with locations
    pred_df = pd.DataFrame(pred_rows)

    # Inner join: only pixels that have a prediction
    merged = loc_df.merge(pred_df, on="location_id", how="inner")
    print(f"  Merged (locations inner-join predictions): {len(merged):,} rows")

    # Create GeoDataFrame from points
    geometry = gpd.points_from_xy(merged["longitude"], merged["latitude"])
    pts_gdf  = gpd.GeoDataFrame(merged, geometry=geometry, crs="EPSG:4326")

    # Spatial join: assign each point to the ward that contains it
    joined = gpd.sjoin(pts_gdf, wards_gdf[["ward_id", "ward_name", "geometry"]],
                       how="left", predicate="within")

    matched   = joined["ward_id"].notna().sum()
    unmatched = joined["ward_id"].isna().sum()
    print(f"  Spatial join complete in {time.time()-t0:.1f}s")
    print(f"  Matched pixels:   {matched:,}")
    print(f"  Unmatched pixels: {unmatched:,} "
          f"({100*unmatched/len(joined):.2f}% — boundary/edge exclusions)")

    # Drop unmatched (outside all ward polygons)
    joined = joined[joined["ward_id"].notna()].copy()

    # ------------------------------------------------------------------
    # Step 6: Compute per-ward aggregates
    # ------------------------------------------------------------------
    print("\n[6/6] Computing ward-level aggregates and priority scores...")

    agg = (
        joined
        .groupby(["ward_id", "ward_name"])
        .agg(
            mean_predicted_lst=("predicted_lst", "mean"),
            max_predicted_lst =("predicted_lst", "max"),
            mean_ndvi         =("ndvi",           "mean"),
            mean_ndbi         =("ndbi",           "mean"),
            mean_population   =("population",     "mean"),
            pixel_count       =("location_id",    "count"),
            # Ward centroid: mean lat/lon of all pixels within the ward.
            # Used by GET /wards/live-temperature to query Open-Meteo at the
            # correct geographic location for each ward.
            centroid_lat      =("latitude",       "mean"),
            centroid_lon      =("longitude",      "mean"),
        )
        .reset_index()
    )

    # Round centroids to 6 decimal places (~0.1 m precision — more than enough)
    agg["centroid_lat"] = agg["centroid_lat"].round(6)
    agg["centroid_lon"] = agg["centroid_lon"].round(6)

    # Compute priority score components (min-max normalised)
    agg["_norm_lst"] = _minmax_norm(agg["mean_predicted_lst"])
    agg["_norm_veg"] = _minmax_norm(1.0 - agg["mean_ndvi"])   # vegetation deficit
    agg["_norm_pop"] = _minmax_norm(agg["mean_population"])

    agg["priority_score"] = (
        W_LST * agg["_norm_lst"]
        + W_VEG * agg["_norm_veg"]
        + W_POP * agg["_norm_pop"]
    ).round(4)

    # Low-confidence flag
    agg["low_confidence"] = agg["pixel_count"] < LOW_CONFIDENCE_THRESHOLD

    # Timestamp
    now = datetime.datetime.utcnow().isoformat(sep=" ", timespec="seconds")
    agg["computed_at"] = now

    # Clean up internal normalisation columns
    agg = agg.drop(columns=["_norm_lst", "_norm_veg", "_norm_pop"])

    # Sort by priority score descending for readability in the output
    agg = agg.sort_values("priority_score", ascending=False).reset_index(drop=True)

    # ── Print summary table ──────────────────────────────────────────
    print("\n" + "="*80)
    print(f"WARD SUMMARY — computed at {now} UTC")
    print("="*80)
    print(f"{'Ward':<38} {'Pixels':>7} {'LST°C':>7} {'NDVI':>6} "
          f"{'Pop':>7} {'Score':>6} {'LowConf'}")
    print("-"*80)
    for _, r in agg.iterrows():
        name_short = r["ward_name"][:36]
        print(
            f"{name_short:<38} {r['pixel_count']:>7,} "
            f"{r['mean_predicted_lst']:>7.2f} {r['mean_ndvi']:>6.3f} "
            f"{r['mean_population']:>7.1f} {r['priority_score']:>6.4f} "
            f"{'YES' if r['low_confidence'] else 'no'}"
        )
    print("-"*80)
    total_pixels = agg["pixel_count"].sum()
    print(f"{'Total pixels in wards:':<38} {total_pixels:>7,}")
    print(f"{'Unmatched (excluded):':<38} {unmatched:>7,}")
    print("="*80)

    # ── Upsert to Supabase ───────────────────────────────────────────
    if dry_run:
        print("\n[DRY-RUN] Skipping Supabase upsert. DataFrame returned.")
    else:
        print("\nUpserting ward_summary to Supabase...")
        records = agg.to_dict(orient="records")
        # Convert numpy types to Python native for JSON serialisation
        for rec in records:
            for k, v in rec.items():
                if hasattr(v, "item"):
                    rec[k] = v.item()
                elif isinstance(v, float) and math.isnan(v):
                    rec[k] = None

        supabase.table("ward_summary").upsert(records).execute()
        print(f"  Upserted {len(records)} ward rows into ward_summary. ✅")

    return agg


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build and upsert ward-level heat-vulnerability summaries."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run the pipeline but skip writing to Supabase.",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("  UrbanLensAI — Ward Summary Builder")
    print("=" * 60)
    result = build_ward_summary(dry_run=args.dry_run)
    print(f"\nDone. {len(result)} wards processed.")
