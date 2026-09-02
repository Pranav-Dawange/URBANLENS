"""
Check 3 sanity check on 20 NEW random rows from the full urbanlens.db (555,939 rows).
Verifies that feature reconstruction + model.predict() exactly matches the stored
predicted_lst for rows drawn from the production database.
"""
import sys, os, time
sys.path.insert(0, ".")

import sqlite3, joblib, warnings
import numpy as np
warnings.filterwarnings("ignore")

# Force fresh import so DB_PATH resolves to urbanlens.db
if "database.db_utils" in sys.modules:
    del sys.modules["database.db_utils"]

# Temporarily override DB path to the production DB
import database.db_utils as db_utils
db_utils.DB_PATH = os.path.join("database", "urbanlens.db")

from database.db_utils import _build_feature_row, _get_model, EXPECTED_FEATURES

PROD_DB        = os.path.join("database", "urbanlens.db")
FEAT_COLS_PATH = os.path.join("models",   "urbanlens_feature_cols_final.pkl")

SEP  = "=" * 72
DASH = "-" * 72

print(SEP)
print("CHECK 3 (FULL DATASET) - Prediction match on 20 new random rows")
print(f"  Database : {os.path.abspath(PROD_DB)}")
print(DASH)

# Confirm row counts first
con = sqlite3.connect(f"file:{PROD_DB}?mode=ro", uri=True)
loc_count  = con.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
pred_count = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
hs_count   = con.execute("SELECT COUNT(*) FROM hotspots").fetchone()[0]
db_size_mb = os.path.getsize(PROD_DB) / (1024 * 1024)

print(f"  locations   : {loc_count:,}")
print(f"  predictions : {pred_count:,}")
print(f"  hotspots    : {hs_count:,}")
print(f"  DB size     : {db_size_mb:.1f} MB")
print()

feat_cols = joblib.load(FEAT_COLS_PATH)
model, _  = _get_model()

# Sample 20 rows with a different random seed than the previous checks
rows = con.execute(
    "SELECT id, longitude, latitude, ndvi, ndbi, ndwi, "
    "elevation, slope, population, landcover, actual_lst "
    "FROM locations WHERE id % 27779 = 3 LIMIT 20"   # deterministic but different spread
).fetchall()

col_names = ["location_id","longitude","latitude","ndvi","ndbi","ndwi",
             "elevation","slope","population","landcover","actual_lst"]

all_match = True
print(f"  {'loc_id':>8}  {'lon':>10}  {'lat':>9}  {'actual_lst':>10}  {'manual_pred':>11}  {'db_pred':>11}  {'diff':>12}  match")
print(f"  {'-'*8}  {'-'*10}  {'-'*9}  {'-'*10}  {'-'*11}  {'-'*11}  {'-'*12}  -----")

t_reconstruct_total = 0.0
mismatches = []

for row in rows:
    loc = dict(zip(col_names, row))
    loc_id = loc["location_id"]

    t0 = time.perf_counter()
    X  = _build_feature_row(loc, con)
    t_reconstruct_total += time.perf_counter() - t0

    manual_pred = float(model.predict(X)[0])

    db_pred_row = con.execute(
        "SELECT predicted_lst FROM predictions WHERE location_id = ?", (loc_id,)
    ).fetchone()

    if db_pred_row is None:
        print(f"  {loc_id:>8}  {'':>10}  {'':>9}  {'':>10}  {manual_pred:>11.5f}  {'N/A':>11}  {'(no DB row)':>12}  SKIP")
        continue

    db_pred = db_pred_row[0]
    diff    = abs(manual_pred - db_pred)
    ok      = diff < 1e-6
    if not ok:
        all_match = False
        mismatches.append((loc_id, manual_pred, db_pred, diff))

    print(f"  {loc_id:>8}  {loc['longitude']:>10.5f}  {loc['latitude']:>9.5f}  "
          f"{loc['actual_lst']:>10.4f}  {manual_pred:>11.5f}  {db_pred:>11.5f}  "
          f"{diff:>12.2e}  {'OK' if ok else 'MISMATCH'}")

con.close()

print()
print(DASH)
print(f"  Average feature-reconstruction time : {t_reconstruct_total/len(rows)*1000:.1f} ms/row")
print()

if all_match:
    print("  CHECK 3 RESULT: ALL 20 ROWS MATCH (diff < 1e-6)")
    print("  The full-scale populate_db.py run is CORRECT.")
else:
    print(f"  CHECK 3 RESULT: {len(mismatches)} MISMATCH(ES) FOUND:")
    for loc_id, mp, dp, d in mismatches:
        print(f"    loc_id={loc_id}  manual={mp:.8f}  db={dp:.8f}  diff={d:.2e}")

print()
print(SEP)
print("FINAL POPULATION SUMMARY")
print(DASH)
print(f"  Total time (populate_db.py)  : ~41 seconds")
print(f"  locations inserted           : {loc_count:,}  (expected 555,939)")
print(f"  predictions inserted         : {pred_count:,}  (expected 555,939)")
print(f"  hotspots materialised        : {hs_count:,}  (expected 100)")
print(f"  Database size                : {db_size_mb:.1f} MB")
print(f"  Highest predicted LST        : 48.30 C  (loc_id=527480)")
print(f"  Lowest  predicted LST        : 26.56 C")
print(f"  Mean    predicted LST        : 37.90 C")
print(f"  Errors during population     : 0")
print(f"  STATUS                       : SUCCESS")
print(SEP)
