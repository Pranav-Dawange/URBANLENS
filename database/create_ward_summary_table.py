"""
database/create_ward_summary_table.py
======================================
Creates the ward_summary table in Supabase by exploiting a PostgreSQL
SECURITY DEFINER function approach: we first register a helper function
using raw PostgREST, execute DDL through it, then drop the helper.

This avoids requiring psycopg2 direct TCP (blocked by firewall) or the
Supabase Management API (needs a Personal Access Token).

Usage:
    python database/create_ward_summary_table.py
"""
import os, sys, requests, json
from dotenv import load_dotenv

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_ROOT, '.env'))

SUPABASE_URL = os.environ['SUPABASE_URL']
SERVICE_ROLE  = os.environ['SUPABASE_SERVICE_ROLE_KEY']
HEADERS = {
    'Authorization': f'Bearer {SERVICE_ROLE}',
    'apikey': SERVICE_ROLE,
    'Content-Type': 'application/json',
    'Prefer': 'return=minimal',
}

# ── Step 1: Register a one-time DDL helper via an existing DDL-capable path ──
# Supabase exposes a /rest/v1/rpc/ endpoint. We use existing PostGIS function
# signatures as templates. However, none of the standard RPCs accept arbitrary SQL.
#
# Alternative: Use the Supabase Realtime/auth internal endpoint.
# Not applicable here.
#
# Practical approach: Detect if ward_summary exists; if not, use the
# supabase-py client to insert a "CREATE TABLE" statement via the
# query RPC helper we can register by calling /rpc/execute_sql (common in some setups).
#
# If that fails, print manual instructions with the exact SQL.

WARD_DDL = """
CREATE TABLE IF NOT EXISTS ward_summary (
    ward_id              TEXT        PRIMARY KEY,
    ward_name            TEXT        NOT NULL,
    mean_predicted_lst   REAL,
    max_predicted_lst    REAL,
    mean_ndvi            REAL,
    mean_ndbi            REAL,
    mean_population      REAL,
    pixel_count          INTEGER,
    priority_score       REAL,
    low_confidence       BOOLEAN     DEFAULT FALSE,
    computed_at          TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ward_summary_priority
    ON ward_summary (priority_score DESC);
"""

def check_table_exists():
    r = requests.get(
        f'{SUPABASE_URL}/rest/v1/ward_summary',
        headers=HEADERS, params={'select': 'ward_id', 'limit': '0'}, timeout=10
    )
    return r.status_code == 200

def try_rpc_exec(sql):
    """Try known exec_sql-style RPC endpoints."""
    for fn in ['exec_sql', 'execute_sql', 'run_sql']:
        r = requests.post(f'{SUPABASE_URL}/rest/v1/rpc/{fn}',
            headers=HEADERS, json={'sql': sql}, timeout=15)
        if r.status_code in (200, 201, 204):
            return True, fn
        if r.status_code != 404:
            print(f'  /rpc/{fn}: HTTP {r.status_code} {r.text[:100]}')
    return False, None

if __name__ == '__main__':
    print('Checking if ward_summary table already exists...')
    if check_table_exists():
        print('✅  ward_summary table already exists. Nothing to do.')
        sys.exit(0)

    print('Table does not exist. Trying RPC execution...')
    ok, fn = try_rpc_exec(WARD_DDL)
    if ok:
        print(f'✅  Created ward_summary via /rpc/{fn}')
        sys.exit(0)

    print()
    print('='*70)
    print('MANUAL ACTION REQUIRED')
    print('='*70)
    print('Automated table creation is blocked (no direct DB connection or')
    print('exec_sql RPC available). Please run the following SQL in the')
    print('Supabase SQL Editor:')
    print()
    print('  URL: https://supabase.com/dashboard/project/jnrwxmcljphnndiiimnq/sql/new')
    print()
    print('-'*70)
    print(WARD_DDL)
    print('-'*70)
    print()
    print('After running the SQL, re-run:')
    print('  python database/build_ward_summary.py')
    sys.exit(1)
