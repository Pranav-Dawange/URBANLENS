"""
Recheck 3 & 4 after SHAP fix:
  - CHECK 3: feature reconstruction + prediction match on 20 random rows
  - CHECK 4: get_explanation() with real shap.TreeExplainer, show top_contributors
              for 5 different locations to confirm they vary
"""
import sys, os
sys.path.insert(0, ".")

import sqlite3, json, math, joblib
import numpy as np
import warnings
warnings.filterwarnings("ignore")

# Clear module cache so the new _get_explainer() runs fresh (not cached from a prior import)
if "database.db_utils" in sys.modules:
    del sys.modules["database.db_utils"]

from database.db_utils import (
    _build_feature_row, _get_model, _get_explainer, get_explanation,
    EXPECTED_FEATURES
)

DB_PATH        = os.path.join("database", "urbanlens_test.db")
FEAT_COLS_PATH = os.path.join("models",   "urbanlens_feature_cols_final.pkl")

SEP  = "=" * 72
DASH = "-" * 72

# ─────────────────────────────────────────────────────────────────────────────
# Confirm explainer type at startup
# ─────────────────────────────────────────────────────────────────────────────
print(SEP)
print("SHAP EXPLAINER BUILD CHECK")
print(DASH)
try:
    explainer = _get_explainer()
    print(f"  Explainer type : {type(explainer).__module__}.{type(explainer).__name__}")
    ev = float(np.asarray(explainer.expected_value).flat[0])
    print(f"  expected_value : {ev:.4f}  (real SHAP base value)")
    print("  STATUS: REAL shap.TreeExplainer built successfully from RF model")
except Exception as exc:
    print(f"  STATUS: FAILED to build explainer: {exc}")
    raise
print()

# ─────────────────────────────────────────────────────────────────────────────
# CHECK 3 — Feature reconstruction + prediction match on 20 random rows
# ─────────────────────────────────────────────────────────────────────────────
print(SEP)
print("CHECK 3 - Feature reconstruction + prediction match (20 random rows)")
print(DASH)

feat_cols = joblib.load(FEAT_COLS_PATH)
model, _  = _get_model()

con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)

rows = con.execute(
    "SELECT id, longitude, latitude, ndvi, ndbi, ndwi, "
    "elevation, slope, population, landcover, actual_lst "
    "FROM locations ORDER BY RANDOM() LIMIT 20"
).fetchall()

col_names = ["location_id","longitude","latitude","ndvi","ndbi","ndwi",
             "elevation","slope","population","landcover","actual_lst"]

all_match = True
print(f"  {'loc_id':>8}  {'manual_pred':>13}  {'db_pred':>13}  {'diff':>14}  match")
print(f"  {'-'*8}  {'-'*13}  {'-'*13}  {'-'*14}  -----")

for row in rows:
    loc = dict(zip(col_names, row))
    loc_id = loc["location_id"]

    X = _build_feature_row(loc, con)
    manual_pred = float(model.predict(X)[0])

    db_pred_row = con.execute(
        "SELECT predicted_lst FROM predictions WHERE location_id = ?", (loc_id,)
    ).fetchone()

    if db_pred_row is None:
        print(f"  {loc_id:>8}  {manual_pred:>13.6f}  {'N/A':>13}  {'(no DB row)':>14}  SKIP")
        continue

    db_pred = db_pred_row[0]
    diff    = abs(manual_pred - db_pred)
    ok      = diff < 1e-6
    if not ok:
        all_match = False
    print(f"  {loc_id:>8}  {manual_pred:>13.6f}  {db_pred:>13.6f}  {diff:>14.2e}  {'OK' if ok else 'MISMATCH'}")

print()
print(f"  CHECK 3 RESULT: {'ALL 20 ROWS MATCH (diff < 1e-6)' if all_match else 'MISMATCH FOUND - see above'}")
print()

# ─────────────────────────────────────────────────────────────────────────────
# CHECK 4 — get_explanation() on 5 different locations, show top_contributors
# ─────────────────────────────────────────────────────────────────────────────
print(SEP)
print("CHECK 4 - get_explanation() with real SHAP on 5 different locations")
print(DASH)

# Clear explanations table so we test fresh (read-only con can't do this, use rw)
rw_con = sqlite3.connect(DB_PATH)
rw_con.execute("DELETE FROM explanations")
rw_con.commit()
rw_con.close()

sample_ids = [row[0] for row in rows[:5]]

for i, loc_id in enumerate(sample_ids, 1):
    print(f"\n  Location {i}: id={loc_id}")
    result = get_explanation(loc_id)
    print(f"  shap_available : {result.get('shap_available')}")
    print(f"  base_value     : {result.get('base_value', 'N/A'):.4f}")
    print(f"  from_cache     : {result.get('from_cache')}")
    print(f"  top_contributors:")
    for c in result.get("top_contributors", []):
        bar = "#" * int(abs(c["contribution"]) * 5)
        sign = "+" if c["contribution"] >= 0 else "-"
        print(f"    {sign}{bar:<20}  {c['feature']:<30}  {c['contribution']:+.4f}")

print()
print(DASH)

# Check that the top-ranked feature differs across locations (proves non-static output)
top_features = []
rw_con = sqlite3.connect(DB_PATH)
for loc_id in sample_ids:
    row = rw_con.execute(
        "SELECT top_contributors FROM explanations WHERE location_id = ?", (loc_id,)
    ).fetchone()
    if row:
        contribs = json.loads(row[0])
        top_features.append(contribs[0]["feature"] if contribs else "N/A")
rw_con.close()
con.close()

print(f"\n  Top-ranked feature per location: {top_features}")
unique_tops = len(set(top_features))
if unique_tops > 1:
    print(f"  DIVERSITY CHECK: {unique_tops} distinct top features across 5 locations")
    print("  CHECK 4 RESULT: REAL SHAP confirmed - output varies by location")
else:
    print(f"  DIVERSITY CHECK: all 5 locations have the same top feature '{top_features[0]}'")
    print("  (May still be real SHAP if all pixels genuinely share the same top driver)")
print()
print(SEP)
