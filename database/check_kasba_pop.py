import os
import sys
import pandas as pd
import geopandas as gpd
from dotenv import load_dotenv
from supabase import create_client

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database.build_ward_summary import _fetch_all_rows, _make_ward_id

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(dotenv_path=os.path.join(_ROOT, ".env"))
supabase = create_client(os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", ""))

wards_gdf = gpd.read_file(os.path.join(_ROOT, "data", "pune-admin-wards.geojson"))
wards_gdf = wards_gdf[["name", "geometry"]].copy()
wards_gdf["ward_id"] = wards_gdf["name"].apply(_make_ward_id)
wards_gdf = wards_gdf.set_crs("EPSG:4326", allow_override=True)

loc_rows = _fetch_all_rows(supabase, table="locations", columns="id, longitude, latitude, population")
loc_df = pd.DataFrame(loc_rows)
loc_df = loc_df.rename(columns={"id": "location_id"})

geometry = gpd.points_from_xy(loc_df["longitude"], loc_df["latitude"])
pts_gdf  = gpd.GeoDataFrame(loc_df, geometry=geometry, crs="EPSG:4326")

joined = gpd.sjoin(pts_gdf, wards_gdf[["ward_id", "geometry"]], how="left", predicate="within")

kasba = joined[joined["ward_id"] == "admin-ward-08-kasbavishrambaugwada"]
print(f"Stats for KasbaVishrambaugwada (pixels: {len(kasba)}):")
print(f"Mean: {kasba['population'].mean()}")
print(f"Min:  {kasba['population'].min()}")
print(f"Max:  {kasba['population'].max()}")
