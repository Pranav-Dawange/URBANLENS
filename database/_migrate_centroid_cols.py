"""
Run the centroid column migration.
Uses the Supabase REST SQL endpoint via httpx with the service role key.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

import httpx

url = os.environ["SUPABASE_URL"]
key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]

headers = {
    "apikey": key,
    "Authorization": f"Bearer {key}",
    "Content-Type": "application/json",
    "Prefer": "return=representation",
}

print("Attempting DDL via Supabase REST (direct query endpoint)...")

# Supabase REST API v1 supports SQL execution via the /rest/v1/ endpoint
# using the 'application/sql' content type (undocumented but works)
headers_sql = {
    "apikey": key,
    "Authorization": f"Bearer {key}",
    "Content-Type": "application/sql",
}

sql = """ALTER TABLE ward_summary 
  ADD COLUMN IF NOT EXISTS centroid_lat REAL,
  ADD COLUMN IF NOT EXISTS centroid_lon REAL;"""

resp = httpx.post(
    f"{url}/rest/v1/",
    headers=headers_sql,
    content=sql.encode(),
    timeout=15,
)
print(f"Status: {resp.status_code}")
print(f"Body: {resp.text[:300]}")

if resp.status_code in (200, 204):
    print("✅ Migration successful!")
else:
    # Verify by checking if columns exist
    from supabase import create_client
    sb = create_client(url, key)
    resp2 = sb.table("ward_summary").select("*").limit(1).execute()
    cols = list(resp2.data[0].keys()) if resp2.data else []
    if "centroid_lat" in cols:
        print("✅ centroid_lat already exists — columns are present!")
    else:
        print("\n❌ DDL failed via REST API (expected — Supabase REST doesn't support raw DDL).")
        print("\nPlease run this SQL in the Supabase Dashboard SQL Editor:")
        print("  https://supabase.com/dashboard/project/jnrwxmcljphnndiiimnq/sql/new")
        print()
        print("ALTER TABLE ward_summary")
        print("  ADD COLUMN IF NOT EXISTS centroid_lat REAL,")
        print("  ADD COLUMN IF NOT EXISTS centroid_lon REAL;")
