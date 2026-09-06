import os
import sys
import pandas as pd
from dotenv import load_dotenv
from supabase import create_client, Client

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database.db_utils as dbu
from database.build_ward_summary import _fetch_all_rows

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(dotenv_path=os.path.join(_ROOT, ".env"))
url = os.environ.get("SUPABASE_URL", "")
key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
supabase = create_client(url, key)

print("Fetching locations...")
loc_rows = _fetch_all_rows(supabase, table="locations", columns="id, longitude, latitude, population")
df = pd.DataFrame(loc_rows)
print(f"City-wide population max: {df['population'].max()}")
print(f"City-wide population min: {df['population'].min()}")
print(f"City-wide population mean: {df['population'].mean()}")

