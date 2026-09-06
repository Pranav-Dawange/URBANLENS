import os
import sys
import pandas as pd
import geopandas as gpd
import matplotlib.pyplot as plt
from dotenv import load_dotenv
from supabase import create_client
import math

# Load env and setup Supabase
sys.path.insert(0, os.path.dirname(os.path.abspath('database/build_ward_summary.py')))
load_dotenv('.env')

SUPABASE_URL = os.environ['SUPABASE_URL']
SUPABASE_KEY = os.environ['SUPABASE_SERVICE_ROLE_KEY']
supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

# 1. Load Wards
wards_gdf = gpd.read_file('data/pune-admin-wards.geojson')

# 2. Fetch Locations (we just need id, lon, lat)
# We can do this in batches of 10,000 to be faster since we only pull 3 columns
print("Fetching locations...")
all_locs = []
batch_size = 5000
for offset in range(0, 600000, batch_size):
    resp = supabase.table('locations').select('id, longitude, latitude').range(offset, offset + batch_size - 1).execute()
    data = resp.data
    if not data:
        break
    all_locs.extend(data)
    if offset % 50000 == 0:
        print(f"  Fetched {len(all_locs)}...")

df = pd.DataFrame(all_locs)
print(f"Total points: {len(df)}")

# 3. Spatial Join
gdf = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df['longitude'], df['latitude']), crs="EPSG:4326")
print("Running spatial join...")
joined = gpd.sjoin(gdf, wards_gdf, how="left", predicate="within")

assigned = joined[joined['index_right'].notna()]
unassigned = joined[joined['index_right'].isna()]

print(f"Assigned: {len(assigned)}")
print(f"Unassigned: {len(unassigned)}")

# 4. Plot
print("Plotting...")
fig, ax = plt.subplots(figsize=(12, 10))

# Plot unassigned (red)
unassigned.plot(ax=ax, color='red', markersize=0.5, alpha=0.5, label='Unassigned Pixels')

# Plot assigned (blue)
assigned.plot(ax=ax, color='blue', markersize=0.5, alpha=0.5, label='Assigned Pixels')

# Plot ward boundaries (black)
wards_gdf.boundary.plot(ax=ax, color='black', linewidth=1.5, label='PMC Ward Boundaries')

plt.title('UrbanLensAI Coverage: Assigned vs Unassigned Pixels', fontsize=16)
plt.legend(markerscale=10) # make legend markers visible
plt.axis('off')

out_path = r'C:\Users\hp\.gemini\antigravity-ide\brain\eed93dfe-23c7-4b99-a5d3-3131d544eba8\coverage_map.png'
plt.savefig(out_path, dpi=300, bbox_inches='tight')
print(f"Saved plot to {out_path}")
