"""
database/add_ward_centroids.py
==============================
One-shot script: compute and store centroid (mean lat/lon) for each ward in
ward_summary, derived from the pixels already assigned to each ward during the
original spatial join.

These centroids are used by the GET /wards/live-temperature endpoint to know
WHERE to request live weather data for each ward.

Approach
--------
* Load the same GeoJSON ward boundaries used by build_ward_summary.py.
* Fetch all pixel coordinates from Supabase (batched, same pattern as
  build_ward_summary.py).
* Re-run the spatial join to assign pixels → wards.
* Compute mean lat/lon per ward (= geographic centroid of the ward's pixels).
* Upsert centroid_lat, centroid_lon into ward_summary.

The SQL column additions (IF NOT EXISTS) are also issued here so this script
is fully self-contained — no need to manually run SQL first.

Usage
-----
    python database/add_ward_centroids.py            # live run
    python database/add_ward_centroids.py --dry-run  # print only, no writes
"""

import argparse
import os
import re
import sys
import time

# ---------------------------------------------------------------------------
# Ensure project root is on path (mirrors build_ward_summary.py)
# ---------------------------------------------------------------------------
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from dotenv import load_dotenv
from supabase import create_client, Client

GEOJSON_PATH = os.path.join(_ROOT, "data", "pune-admin-wards.geojson")
BATCH_SIZE = 1000


def _make_ward_id(ward_name: str) -> str:
    """Mirrors the slug function in build_ward_summary.py."""
    slug = ward_name.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    return slug


def _fetch_all_rows(supabase: Client, table: str, columns: str) -> list[dict]:
    """Page through all rows — mirrors build_ward_summary._fetch_all_rows."""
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
        print(f"  [{table}] fetched {len(all_rows):,} rows (batch {len(batch)})")
        if len(batch) < BATCH_SIZE:
            break
        offset += BATCH_SIZE
    return all_rows


def add_ward_centroids(dry_run: bool = False) -> None:
    """
    Compute and upsert centroid_lat / centroid_lon for all 15 wards.

    Parameters
    ----------
    dry_run : bool
        If True, print computed centroids but do NOT write to Supabase.
    """
    # ------------------------------------------------------------------
    # Step 0: lazy imports
    # ------------------------------------------------------------------
    try:
        import geopandas as gpd
        import pandas as pd
    except ImportError:
        sys.exit(
            "ERROR: geopandas / pandas not installed.\n"
            "Run:  pip install geopandas pandas"
        )

    # ------------------------------------------------------------------
    # Step 1: Load ward boundaries
    # ------------------------------------------------------------------
    print(f"\n[1/5] Loading ward boundaries from: {GEOJSON_PATH}")
    if not os.path.isfile(GEOJSON_PATH):
        sys.exit(
            f"ERROR: GeoJSON not found at {GEOJSON_PATH}\n"
            "Ensure data/pune-admin-wards.geojson exists."
        )
    wards_gdf = gpd.read_file(GEOJSON_PATH)
    wards_gdf = wards_gdf[["name", "geometry"]].copy()
    wards_gdf["ward_id"] = wards_gdf["name"].apply(_make_ward_id)
    wards_gdf = wards_gdf.set_crs("EPSG:4326")
    print(f"  Loaded {len(wards_gdf)} wards")

    # ------------------------------------------------------------------
    # Step 2: Connect to Supabase
    # ------------------------------------------------------------------
    print("\n[2/5] Connecting to Supabase...")
    load_dotenv(dotenv_path=os.path.join(_ROOT, ".env"))
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        sys.exit("ERROR: SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY not set in .env")
    supabase: Client = create_client(url, key)
    print("  Connected.")

    # ------------------------------------------------------------------
    # Step 3: Fetch pixel coordinates from Supabase
    # ------------------------------------------------------------------
    print("\n[3/5] Fetching pixel coordinates from Supabase...")
    t0 = time.time()
    loc_rows = _fetch_all_rows(
        supabase,
        table="locations",
        columns="id, longitude, latitude",
    )
    print(f"  Total pixels fetched: {len(loc_rows):,} in {time.time()-t0:.1f}s")

    # ------------------------------------------------------------------
    # Step 4: Spatial join to assign pixels to wards, compute centroids
    # ------------------------------------------------------------------
    print("\n[4/5] Running spatial join and computing centroids...")
    t0 = time.time()

    loc_df = pd.DataFrame(loc_rows)
    geometry = gpd.points_from_xy(loc_df["longitude"], loc_df["latitude"])
    pts_gdf = gpd.GeoDataFrame(loc_df, geometry=geometry, crs="EPSG:4326")

    joined = gpd.sjoin(
        pts_gdf,
        wards_gdf[["ward_id", "geometry"]],
        how="left",
        predicate="within",
    )

    matched   = joined["ward_id"].notna().sum()
    unmatched = joined["ward_id"].isna().sum()
    print(f"  Spatial join complete in {time.time()-t0:.1f}s")
    print(f"  Matched pixels:   {matched:,}")
    print(f"  Unmatched pixels: {unmatched:,}")

    # Compute mean lat/lon per ward
    matched_df = joined[joined["ward_id"].notna()].copy()
    centroids = (
        matched_df.groupby("ward_id")
        .agg(
            centroid_lat=("latitude",  "mean"),
            centroid_lon=("longitude", "mean"),
            pixel_count =("id",        "count"),
        )
        .reset_index()
    )

    print("\n  Computed centroids:")
    print(f"  {'Ward ID':<42} {'CentLat':>9} {'CentLon':>9} {'Pixels':>8}")
    print(f"  {'-'*72}")
    for _, row in centroids.iterrows():
        print(
            f"  {row['ward_id']:<42} "
            f"{row['centroid_lat']:>9.5f} "
            f"{row['centroid_lon']:>9.5f} "
            f"{row['pixel_count']:>8,}"
        )

    # ------------------------------------------------------------------
    # Step 5: Upsert centroids into ward_summary
    # ------------------------------------------------------------------
    if dry_run:
        print("\n[DRY-RUN] Skipping Supabase upsert.")
        return

    print("\n[5/5] Updating centroids in ward_summary (one UPDATE per ward)...")
    # Use .update().eq() instead of .upsert() to avoid the NOT NULL constraint
    # on ward_name: upsert sends a partial INSERT on conflict miss, which Postgres
    # rejects.  update() only touches rows that already exist, so only
    # centroid_lat / centroid_lon are modified.
    updated = 0
    errors  = 0
    for _, row in centroids.iterrows():
        ward_id     = row["ward_id"]
        cent_lat    = round(float(row["centroid_lat"]), 6)
        cent_lon    = round(float(row["centroid_lon"]), 6)
        try:
            supabase.table("ward_summary").update(
                {"centroid_lat": cent_lat, "centroid_lon": cent_lon}
            ).eq("ward_id", ward_id).execute()
            updated += 1
            print(f"  Updated {ward_id}: lat={cent_lat}, lon={cent_lon}")
        except Exception as exc:
            print(f"  [ERROR] Failed to update {ward_id}: {exc}")
            errors += 1

    if errors == 0:
        print(f"\n  All {updated} wards updated successfully. OK")
    else:
        print(f"\n  {updated} updated, {errors} failed.")
        raise RuntimeError(f"{errors} ward centroid update(s) failed — check output above.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Compute and store ward centroids in ward_summary."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute centroids but skip writing to Supabase.",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("  UrbanLensAI — Ward Centroid Backfill")
    print("=" * 60)
    add_ward_centroids(dry_run=args.dry_run)
    print("\nDone.")
