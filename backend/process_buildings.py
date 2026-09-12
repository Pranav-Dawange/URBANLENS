"""
backend/process_buildings.py
============================
One-time processing script that enriches Pune building footprints with
LST/NDVI/NDBI/population/landcover data from the UrbanLensAI dataset.

Strategy: Local CSV + bulk geopandas sjoin_nearest
---------------------------------------------------
Building count: 225,218 polygon footprints (225,406 total, 188 OSM nodes dropped)

WHY NOT one-by-one get_nearest_location() API calls:
  225,218 × ~30 ms per Supabase RPC = ~1.9 hours, and Supabase free-tier
  statement timeouts (PostgreSQL 57014) kill long sessions mid-way.

WHY NOT Supabase full-table pagination:
  Attempted (555,939 rows in ~556 pages), but Supabase free-tier killed
  the session at page 450 / 550k rows (statement_timeout = 57014).

CHOSEN APPROACH — local CSV + sjoin_nearest:
  The file data/UrbanLensAI_Pune_Dataset_Benchmarked.csv is the complete
  555,939-row dataset already on disk (75 MB), with columns:
    LST_C, NDVI, NDBI, NDWI, Elevation, Slope, Population_corrected,
    LandCover, Longitude, Latitude
  Loading it locally takes ~5 seconds. We build a GeoDataFrame and run
  geopandas sjoin_nearest (STRtree index, O(n log m)) to assign each
  building centroid its nearest 30m grid pixel. No Supabase calls at all.

  LST_C is the actual satellite-measured Land Surface Temperature — the
  ground truth the RF model was trained to predict — which is equally
  (arguably more) informative than the model's predicted_lst for a 3D
  urban heat visualisation.

Usage:
    cd <project root>
    python backend/process_buildings.py

Output:
    data/pune_buildings_enriched.geojson
"""

import os
import sys
import time

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_ROOT          = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILDINGS_PATH = os.path.join(_ROOT, "data", "Pune_Buildings.geojson")
CSV_PATH       = os.path.join(_ROOT, "data", "UrbanLensAI_Pune_Dataset_Benchmarked.csv")
ENRICHED_PATH  = os.path.join(_ROOT, "data", "pune_buildings_enriched.geojson")

# ---------------------------------------------------------------------------
# Check dependencies
# ---------------------------------------------------------------------------
try:
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import Point
    import numpy as np
except ImportError as e:
    print(f"[ERROR] Missing dependency: {e}")
    print("Install with: pip install geopandas shapely pandas numpy")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Step 1: Load building footprints → GeoDataFrame
# ---------------------------------------------------------------------------
def load_buildings(path: str) -> gpd.GeoDataFrame:
    """
    Load the Pune buildings GeoJSON into a GeoDataFrame.
    Filters to Polygon and MultiPolygon geometries only (drops 188 node Points).
    """
    print(f"\n[1/5] Loading buildings from {os.path.basename(path)} ...")
    t0 = time.time()
    gdf = gpd.read_file(path)
    elapsed = time.time() - t0
    print(f"      Loaded {len(gdf):,} features in {elapsed:.1f}s")
    print(f"      Geometry types: {gdf.geometry.geom_type.value_counts().to_dict()}")

    # Drop Point geometries — OSM nodes, not building footprints
    before = len(gdf)
    gdf = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    dropped = before - len(gdf)
    if dropped:
        print(f"      Dropped {dropped:,} Point geometries (OSM nodes, not footprints)")
    print(f"      Retained {len(gdf):,} polygon buildings")

    # Ensure WGS-84 CRS
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs("EPSG:4326")

    return gdf


# ---------------------------------------------------------------------------
# Step 2: Compute building centroids (projected CRS for accuracy)
# ---------------------------------------------------------------------------
def compute_centroids(buildings_gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Create a GeoDataFrame where each geometry is the building's centroid Point.
    Projects to UTM zone 43N (EPSG:32643, metrically correct for Pune) before
    computing centroids, then converts back to WGS-84.
    Original polygon geometry is stored in the 'polygon_geometry' column for output.
    """
    print("\n[2/5] Computing building centroids ...")
    t0 = time.time()
    centroids = buildings_gdf.copy()
    centroids["polygon_geometry"] = centroids.geometry

    # UTM zone 43N: metrically correct centroids at Pune (error < 1m)
    centroids.geometry = (
        centroids.geometry
        .to_crs("EPSG:32643")
        .centroid
        .to_crs("EPSG:4326")
    )
    elapsed = time.time() - t0
    print(f"      Computed {len(centroids):,} centroids in {elapsed:.2f}s")
    return centroids


# ---------------------------------------------------------------------------
# Step 3: Load local prediction grid from CSV (no Supabase calls needed)
# ---------------------------------------------------------------------------
def load_grid_from_csv(path: str) -> gpd.GeoDataFrame:
    """
    Load the complete 555,939-row UrbanLensAI dataset from the local CSV file.

    This is much faster and more reliable than paginating Supabase:
      - Local file read: ~5 seconds
      - No network, no timeouts, no authentication
      - Contains all the environmental data we need

    Uses LST_C (actual satellite-measured Land Surface Temperature) which is
    the ground truth value the RF model was trained to predict — equally
    informative for the 3D heat visualisation.
    """
    print(f"\n[3/5] Loading prediction grid from local CSV ...")
    print(f"      {os.path.basename(path)}")
    t0 = time.time()

    df = pd.read_csv(
        path,
        usecols=["Longitude", "Latitude", "LST_C", "NDVI", "NDBI",
                 "Population_corrected", "LandCover"],
        dtype={
            "Longitude": "float32", "Latitude": "float32",
            "LST_C": "float32",    "NDVI": "float32",
            "NDBI": "float32",     "Population_corrected": "float32",
            "LandCover": "int16",
        },
    )
    elapsed = time.time() - t0
    print(f"      Loaded {len(df):,} grid points in {elapsed:.1f}s")

    # Rename to match expected output column names
    df = df.rename(columns={
        "Longitude":            "lon",
        "Latitude":             "lat",
        "LST_C":                "predicted_lst",   # actual measured LST
        "NDVI":                 "ndvi",
        "NDBI":                 "ndbi",
        "Population_corrected": "population",
        "LandCover":            "landcover",
    })

    grid_gdf = gpd.GeoDataFrame(
        df,
        geometry=gpd.points_from_xy(df["lon"], df["lat"]),
        crs="EPSG:4326",
    )
    print(f"      Grid bbox: lon [{df.lon.min():.4f}, {df.lon.max():.4f}], "
          f"lat [{df.lat.min():.4f}, {df.lat.max():.4f}]")
    print(f"      LST_C range: {df.predicted_lst.min():.1f}°C – {df.predicted_lst.max():.1f}°C")
    return grid_gdf


# ---------------------------------------------------------------------------
# Step 4: Spatial join — buildings → nearest grid point
# ---------------------------------------------------------------------------
def spatial_join(
    centroids_gdf: gpd.GeoDataFrame,
    grid_gdf: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """
    Assign each building centroid its nearest grid point using sjoin_nearest.
    Both GeoDataFrames are projected to UTM zone 43N (EPSG:32643, metrically
    correct for Pune) before the join so distances are in metres and the
    STRtree index operates in a flat coordinate system.
    Result geometry is converted back to WGS-84.
    """
    print("\n[4/5] Running spatial join (buildings -> nearest grid point)...")
    t0 = time.time()

    # Project to UTM 43N for metric-accurate nearest-neighbour join
    UTM = "EPSG:32643"
    centroids_utm = centroids_gdf[["geometry"]].to_crs(UTM)
    # Slim the grid to only needed columns; project to same UTM CRS
    grid_cols = ["predicted_lst", "ndvi", "ndbi", "population", "landcover", "geometry"]
    grid_utm  = grid_gdf[grid_cols].to_crs(UTM)

    joined_utm = gpd.sjoin_nearest(
        centroids_utm,
        grid_utm,
        how="left",
        distance_col="dist_to_grid_m",   # In metres (UTM)
        lsuffix="bldg",
        rsuffix="grid",
    )

    # Merge the enriched columns back onto the full centroids GDF (with polygon_geometry etc.)
    enrich_cols = ["predicted_lst", "ndvi", "ndbi", "population", "landcover", "dist_to_grid_m"]
    joined = centroids_gdf.copy()
    for col in enrich_cols:
        if col in joined_utm.columns:
            joined[col] = joined_utm[col].values

    elapsed = time.time() - t0
    n_matched = joined["predicted_lst"].notna().sum()
    print(f"      Joined {len(joined):,} buildings in {elapsed:.1f}s")
    print(f"      Buildings with matched LST: {n_matched:,} / {len(joined):,}")

    if "dist_to_grid_m" in joined.columns:
        joined["dist_to_grid_m"] = joined["dist_to_grid_m"].round(1)
        max_dist  = joined["dist_to_grid_m"].max()
        mean_dist = joined["dist_to_grid_m"].mean()
        print(f"      Distance to nearest grid point: mean={mean_dist:.1f}m, max={max_dist:.1f}m")

    return joined



# ---------------------------------------------------------------------------
# Step 5: Save enriched GeoJSON
# ---------------------------------------------------------------------------
def save_enriched(joined_gdf: gpd.GeoDataFrame, output_path: str) -> None:
    """
    Write the enriched buildings to a GeoJSON file.

    Each building feature will have:
        Original OSM properties (osm_id, building type, name, etc.)
        centroid_lon, centroid_lat — computed centroid coordinates
        predicted_lst              — actual LST_C from the dataset (°C)
        ndvi, ndbi, population, landcover — from nearest 30m grid pixel
        dist_to_grid_m             — distance from centroid to matched pixel
    """
    print(f"\n[5/5] Saving enriched GeoJSON to {os.path.basename(output_path)} ...")
    t0 = time.time()

    out = joined_gdf.copy()

    # ---- Step A: Extract centroid lon/lat WHILE geometry is still centroid Points ----
    # Must do this BEFORE swapping to polygon geometry (avoids AttributeError).
    centroid_geom = out.geometry  # These are the centroid Points from step 2
    out["centroid_lon"] = centroid_geom.x.round(6)
    out["centroid_lat"] = centroid_geom.y.round(6)

    # ---- Step B: Restore original polygon geometry for the GeoJSON output ----
    if "polygon_geometry" in out.columns:
        # Use set_geometry so geopandas properly tracks the new active column
        out = out.set_geometry("polygon_geometry")
        # Drop the old centroid-point geometry column (named 'geometry' from the join)
        if "geometry" in out.columns:
            out = out.drop(columns=["geometry"])

    # ---- Step C: Remove sjoin artifact columns ----
    drop_cols = [c for c in ["index_grid", "index_bldg", "geometry_grid", "dist_to_grid_deg"]
                 if c in out.columns]
    out = out.drop(columns=drop_cols, errors="ignore")

    # Round numeric fields to reduce file size
    for col in ["predicted_lst", "ndvi", "ndbi", "population"]:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce").round(4)

    out.to_file(output_path, driver="GeoJSON")
    elapsed = time.time() - t0
    size_mb = os.path.getsize(output_path) / (1024 * 1024)
    print(f"      Saved {len(out):,} buildings ({size_mb:.1f} MB) in {elapsed:.1f}s")
    print(f"      Output: {output_path}")



# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print("=" * 65)
    print("UrbanLensAI — Building Enrichment Pipeline")
    print("Strategy: local CSV + geopandas sjoin_nearest (no Supabase)")
    print("=" * 65)
    t_total = time.time()

    # Validate inputs exist
    for path, label in [(BUILDINGS_PATH, "buildings GeoJSON"), (CSV_PATH, "dataset CSV")]:
        if not os.path.isfile(path):
            print(f"\n[ERROR] {label} not found: {path}")
            sys.exit(1)

    buildings = load_buildings(BUILDINGS_PATH)
    centroids = compute_centroids(buildings)
    grid      = load_grid_from_csv(CSV_PATH)
    joined    = spatial_join(centroids, grid)
    save_enriched(joined, ENRICHED_PATH)

    total_elapsed = time.time() - t_total
    print(f"\n{'='*65}")
    print(f"Done! Total time: {total_elapsed:.0f}s ({total_elapsed/60:.1f} min)")
    print(f"Enriched file: {ENRICHED_PATH}")
    print(f"{'='*65}")

    # Print a quick sample of the output
    print("\nSample enriched building properties:")
    import json
    with open(ENRICHED_PATH, encoding="utf-8") as f:
        sample = json.load(f)
    for feat in sample.get("features", [])[:3]:
        props = feat.get("properties", {})
        print(
            f"  osm_id={props.get('osm_id')} | "
            f"building={props.get('building')} | "
            f"lst={props.get('predicted_lst')}°C | "
            f"ndvi={props.get('ndvi')} | ndbi={props.get('ndbi')} | "
            f"centroid=[{props.get('centroid_lon')}, {props.get('centroid_lat')}]"
        )


if __name__ == "__main__":
    main()
