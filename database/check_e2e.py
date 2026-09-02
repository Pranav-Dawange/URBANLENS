import sqlite3
import pandas as pd
import numpy as np
import time
import json
import joblib
import math
from database.db_utils import (
    get_nearest_location, get_prediction, get_explanation, get_hotspots, log_simulation,
    _build_feature_row, _get_model
)

DB_PATH = "database/urbanlens_test.db"
MODEL_PATH = "models/urbanlens_rf_deploy_model.pkl"
FEAT_COLS_PATH = "models/urbanlens_feature_cols_final.pkl"
SCHEMA_PATH = "database/schema.sql"

results_summary = []

def print_header(title):
    print("\n" + "="*80)
    print(f" {title}")
    print("="*80)

def pass_fail(check_name, passed, notes=""):
    results_summary.append({
        "check": check_name,
        "status": "PASS" if passed else "FAIL",
        "notes": notes
    })
    status_str = "PASS" if passed else "FAIL"
    print(f"-> {check_name}: {status_str} ({notes})")

try:
    print_header("CHECK 1 - Schema validation")
    con = sqlite3.connect(DB_PATH)
    
    expected_tables = ["locations", "predictions", "explanations", "simulations", "hotspots"]
    tables_found = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    
    missing_tables = [t for t in expected_tables if t not in tables_found]
    if missing_tables:
        pass_fail("Tables Exist", False, f"Missing tables: {missing_tables}")
    else:
        pass_fail("Tables Exist", True, f"All 5 tables exist: {expected_tables}")
        
    for table in expected_tables:
        cols = con.execute(f"PRAGMA table_info({table})").fetchall()
        print(f"\nTable '{table}' columns:")
        for col in cols:
            print(f"  - {col[1]} ({col[2]})")
            
    expected_indexes = ["idx_locations_lon_lat", "idx_predictions_predicted_lst", "idx_hotspots_predicted_lst"]
    indexes_found = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()]
    missing_indexes = [i for i in expected_indexes if i not in indexes_found]
    if missing_indexes:
        pass_fail("Indexes Exist", False, f"Missing indexes: {missing_indexes}")
    else:
        pass_fail("Indexes Exist", True, f"Indexes exist: {expected_indexes}")
        
    print_header("CHECK 2 - Small-sample population test (5,000 rows)")
    
    loc_count = con.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
    pred_count = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
    hs_count = con.execute("SELECT COUNT(*) FROM hotspots").fetchone()[0]
    
    print(f"Row counts:")
    print(f"  locations: {loc_count}")
    print(f"  predictions: {pred_count}")
    print(f"  hotspots: {hs_count}")
    
    pass_fail("Row counts", loc_count == 5000 and pred_count == 5000, f"Locs={loc_count}, Preds={pred_count}")
    
    print("\nSample 5 rows from locations:")
    locs = con.execute("SELECT * FROM locations LIMIT 5").fetchall()
    cols = [col[1] for col in con.execute("PRAGMA table_info(locations)").fetchall()]
    for row in locs:
        print(dict(zip(cols, row)))
        
    print("\nSample 5 rows from predictions:")
    preds = con.execute("SELECT * FROM predictions LIMIT 5").fetchall()
    cols = [col[1] for col in con.execute("PRAGMA table_info(predictions)").fetchall()]
    for row in preds:
        print(dict(zip(cols, row)))

    print_header("CHECK 3 - Feature reconstruction correctness")
    
    loc_row = con.execute("SELECT * FROM locations LIMIT 1").fetchone()
    cols = [col[1] for col in con.execute("PRAGMA table_info(locations)").fetchall()]
    loc_dict = dict(zip(cols, loc_row))
    
    # We need to format loc_dict as db_utils expects
    loc_input = {
        "location_id": loc_dict["id"],
        "longitude": loc_dict["longitude"],
        "latitude": loc_dict["latitude"],
        "ndvi": loc_dict["ndvi"],
        "ndbi": loc_dict["ndbi"],
        "ndwi": loc_dict["ndwi"],
        "elevation": loc_dict["elevation"],
        "slope": loc_dict["slope"],
        "population": loc_dict["population"],
        "landcover": loc_dict["landcover"]
    }
    
    X_reconstructed = _build_feature_row(loc_input, con)
    print("\nReconstructed Feature Vector:")
    print(X_reconstructed.iloc[0].to_dict())
    
    model_feat_cols = joblib.load(FEAT_COLS_PATH)
    recon_cols = list(X_reconstructed.columns)
    
    if recon_cols == model_feat_cols:
        pass_fail("Feature columns match exactly", True, "Both lists contain exactly 25 identical columns in order")
        print("MATCH - Feature columns perfectly align")
    else:
        pass_fail("Feature columns match exactly", False, "Mismatched columns")
        print(f"Mismatched! Reconstructed: {recon_cols}, Model expected: {model_feat_cols}")
        
    model, _ = _get_model()
    manual_pred = model.predict(X_reconstructed)[0]
    
    db_pred = con.execute("SELECT predicted_lst FROM predictions WHERE location_id = ?", (loc_dict["id"],)).fetchone()[0]
    
    diff = abs(manual_pred - db_pred)
    print(f"\nManual Prediction: {manual_pred}")
    print(f"DB Prediction:     {db_pred}")
    print(f"Difference:        {diff}")
    
    if diff < 1e-6:
        pass_fail("Prediction match", True, f"Diff = {diff}")
    else:
        pass_fail("Prediction match", False, f"Diff = {diff}")
        
    print_header("CHECK 4 - db_utils.py function tests")
    
    # get_nearest_location
    nl = get_nearest_location(73.8567, 18.5204)
    print("\nget_nearest_location(73.8567, 18.5204):")
    print(nl)
    # calculate distance
    dist = math.sqrt((nl["longitude"] - 73.8567)**2 + (nl["latitude"] - 18.5204)**2)
    print(f"Distance in degrees: {dist}")
    pass_fail("get_nearest_location", dist < 0.1, f"Returns valid location {dist:.6f} degrees away")
    
    # get_prediction
    pred = get_prediction(nl["location_id"])
    print(f"\nget_prediction({nl['location_id']}):")
    print(pred)
    pass_fail("get_prediction", "predicted_lst" in pred and pred["predicted_lst"] > 0, "Returns valid prediction")
    
    # get_explanation
    expl = get_explanation(nl["location_id"])
    print(f"\nget_explanation({nl['location_id']}):")
    print(expl)
    is_valid_json_struct = isinstance(expl.get("top_contributors"), list)
    pass_fail("get_explanation", is_valid_json_struct, "Returns valid parsed top_contributors list")
    
    # get_hotspots
    hs = get_hotspots(n=10)
    print("\nget_hotspots(10):")
    for idx, h in enumerate(hs):
        print(f"  {idx+1}. ID={h['location_id']} LST={h['predicted_lst']} Rank={h['rank']}")
    is_sorted = all(hs[i]["predicted_lst"] >= hs[i+1]["predicted_lst"] for i in range(len(hs)-1))
    pass_fail("get_hotspots", is_sorted and len(hs) == 10, "Returns 10 hotspots properly sorted")
    
    # log_simulation
    sim_result = {"baseline_LST_C": 35.0, "simulated_LST_C": 34.0, "change_C": -1.0}
    sim_logged = log_simulation(nl["location_id"], {"NDVI": 0.5}, sim_result)
    print(f"\nlog_simulation:")
    print(sim_logged)
    
    # verify
    db_sim = con.execute("SELECT changes_applied, change_c FROM simulations WHERE id = ?", (sim_logged["simulation_id"],)).fetchone()
    print(f"Query from DB: {db_sim}")
    pass_fail("log_simulation", db_sim is not None and "-1" in str(db_sim[1]), "Simulation inserted and verified")

    print_header("CHECK 5 - Error handling test")
    
    # out of bounds coords
    print("\nget_nearest_location(0, 0):")
    nl_out = get_nearest_location(0, 0)
    print(nl_out)
    dist_out = math.sqrt((nl_out["longitude"] - 0)**2 + (nl_out["latitude"] - 0)**2) if nl_out else None
    print(f"Distance in degrees: {dist_out}")
    pass_fail("Nearest location out-of-bounds", nl_out is not None, f"Handles 0,0 gracefully, dist={dist_out}")
    
    # non-existent location prediction
    print("\nget_prediction(999999999):")
    try:
        pred_out = get_prediction(999999999)
        print(pred_out)
        pass_fail("Prediction invalid location", False, "Should have raised exception")
    except ValueError as e:
        print(f"Gracefully caught ValueError: {e}")
        pass_fail("Prediction invalid location", True, f"Caught expected ValueError: {e}")
    except Exception as e:
        print(f"Unexpected exception: {type(e).__name__} {e}")
        pass_fail("Prediction invalid location", False, f"Unexpected exception: {e}")

    print_header("CHECK 6 - Performance sanity check")
    
    # Time nearest location
    t0 = time.time()
    get_nearest_location(73.8567, 18.5204)
    t_nl = time.time() - t0
    
    # Time prediction
    # Clear cache by passing a location that might not have a cached prediction, but wait, 
    # it's from DB. Let's use a random ID.
    import random
    random_id = con.execute("SELECT id FROM locations ORDER BY RANDOM() LIMIT 1").fetchone()[0]
    t0 = time.time()
    get_prediction(random_id)
    t_pred = time.time() - t0
    
    # Time hotspots
    t0 = time.time()
    get_hotspots(10)
    t_hs = time.time() - t0
    
    print(f"get_nearest_location: {t_nl:.4f} seconds")
    print(f"get_prediction:       {t_pred:.4f} seconds")
    print(f"get_hotspots:         {t_hs:.4f} seconds")
    
    pass_fail("Performance < 1s", t_nl < 1.0 and t_pred < 1.0 and t_hs < 1.0, f"nl={t_nl:.3f}s, pred={t_pred:.3f}s, hs={t_hs:.3f}s")
    
finally:
    con.close()
    
print_header("SUMMARY")
print(f"{'CHECK NAME':<40} | {'STATUS':<6} | {'NOTES'}")
print("-" * 80)
for r in results_summary:
    print(f"{r['check']:<40} | {r['status']:<6} | {r['notes']}")
