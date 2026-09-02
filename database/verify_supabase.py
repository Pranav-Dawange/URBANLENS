# -*- coding: utf-8 -*-
"""
database/verify_supabase.py
============================
Six-check health verification for the UrbanLensAI Supabase (PostgreSQL) backend.

Replaces the old database/validate_db.py which targeted local SQLite.
This script is READ-ONLY for checks 1-4 and 6; check 5 (error-handling)
uses only expected-to-fail or synthetic data.

Run AFTER:
  1. schema_postgres.sql has been applied in the Supabase SQL Editor.
  2. populate_db.py --sample (5,000 rows) has completed successfully.

Usage
-----
    # From the project root (d:/Bhavik/VIT/UrbanLensAI):
    python database/verify_supabase.py

    # Strict mode - exits with code 1 on any failure:
    python database/verify_supabase.py --strict

Exit codes
----------
    0  all checks passed (or no failures in non-strict mode)
    1  one or more checks failed (only in --strict mode)
"""

import argparse
import math
import os
import random
import sys
import time
import traceback
import warnings

warnings.filterwarnings("ignore")

# ---------------------------------------------------------------------------
# Load .env before importing db_utils (db_utils also loads it, but loading
# early gives a clearer error if credentials are missing).
# ---------------------------------------------------------------------------
from dotenv import load_dotenv

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(dotenv_path=os.path.join(_ROOT, ".env"))

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

if not SUPABASE_URL or not SUPABASE_KEY:
    print("[FATAL] SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in .env")
    sys.exit(1)

from supabase import create_client
_sb = create_client(SUPABASE_URL, SUPABASE_KEY)

# ---------------------------------------------------------------------------
# Import db_utils (triggers supabase client init inside the module)
# ---------------------------------------------------------------------------
sys.path.insert(0, _ROOT)
import database.db_utils as dbu

# ---------------------------------------------------------------------------
# Verification constants
# ---------------------------------------------------------------------------
SAMPLE_LON = 73.8567   # Pune PMC centroid
SAMPLE_LAT = 18.5204

EXPECTED_TABLES = [
    "locations", "predictions", "explanations", "simulations", "hotspots"
]
EXPECTED_RPC_FUNCTIONS = [
    "nearest_location", "get_neighbours", "get_hotspots_ranked"
]

# LST plausibility range (generous, to accommodate RF extrapolation)
LST_MIN, LST_MAX = 20.0, 60.0

# Performance thresholds (ms) -- warn above these, don't fail
PERF_WARN_MS = 500

# ---------------------------------------------------------------------------
# ANSI colour helpers
# ---------------------------------------------------------------------------
_USE_COLOUR = sys.platform != "win32" or os.environ.get("ANSICON")

def _g(s): return "\033[92m{}\033[0m".format(s) if _USE_COLOUR else s
def _r(s): return "\033[91m{}\033[0m".format(s) if _USE_COLOUR else s
def _y(s): return "\033[93m{}\033[0m".format(s) if _USE_COLOUR else s
def _b(s): return "\033[1m{}\033[0m".format(s)  if _USE_COLOUR else s
def _c(s): return "\033[96m{}\033[0m".format(s) if _USE_COLOUR else s

SEP  = "=" * 70
DASH = "-" * 70


# ---------------------------------------------------------------------------
# Result accumulator
# ---------------------------------------------------------------------------
class R:
    def __init__(self): self.passed = []; self.failed = []; self.warned = []

    def ok(self, name, detail=""):
        self.passed.append((name, detail))
        print("{}  {}".format(_g("  PASS"), name) + ("  -- {}".format(detail) if detail else ""))

    def fail(self, name, detail=""):
        self.failed.append((name, detail))
        print("{}  {}".format(_r("  FAIL"), name) + ("  -- {}".format(detail) if detail else ""))

    def warn(self, name, detail=""):
        self.warned.append((name, detail))
        print("{}  {}".format(_y("  WARN"), name) + ("  -- {}".format(detail) if detail else ""))

    def skip(self, name, reason=""):
        print("{}  {}".format(_y("  SKIP"), name) + ("  -- {}".format(reason) if reason else ""))

    @property
    def all_passed(self): return len(self.failed) == 0


def _approx_eq(a, b, abs_tol=1e-6):
    """Approximate equality check (replaces pytest.approx)."""
    return math.isclose(a, b, abs_tol=abs_tol)


# ===========================================================================
# CHECK 1 -- Schema validation
# ===========================================================================
def check_1_schema(res):
    print(_b("\n[ Check 1 ] Schema -- Tables & RPC Functions"))
    print(DASH)

    all_ok = True
    for tbl in EXPECTED_TABLES:
        try:
            _sb.table(tbl).select("*").limit(0).execute()
            res.ok("Table exists: {}".format(tbl))
        except Exception as exc:
            res.fail("Table exists: {}".format(tbl), str(exc))
            all_ok = False

    # RPC functions -- verified by calling them with safe/minimal params
    rpc_checks = {
        "nearest_location":    {"query_lon": SAMPLE_LON, "query_lat": SAMPLE_LAT},
        "get_neighbours":      {"query_lon": SAMPLE_LON, "query_lat": SAMPLE_LAT, "k": 1},
        "get_hotspots_ranked": {"limit_n": 1},
    }
    for fn_name, params in rpc_checks.items():
        try:
            resp = _sb.rpc(fn_name, params).execute()
            n = len(resp.data) if resp.data else 0
            res.ok("RPC function exists: {}".format(fn_name),
                   "returned {} row(s)".format(n))
        except Exception as exc:
            res.fail("RPC function exists: {}".format(fn_name), str(exc))
            all_ok = False

    return all_ok


# ===========================================================================
# CHECK 2 -- Sample population (row counts)
# ===========================================================================
def check_2_row_counts(res):
    print(_b("\n[ Check 2 ] Sample Population -- Row Counts"))
    print(DASH)

    counts = {}
    for tbl in ["locations", "predictions", "hotspots"]:
        try:
            resp = _sb.table(tbl).select("*", count="exact").limit(0).execute()
            counts[tbl] = resp.count if resp.count is not None else 0
        except Exception as exc:
            res.fail("Row count: {}".format(tbl), str(exc))
            counts[tbl] = -1

    loc_count  = counts.get("locations", 0)
    pred_count = counts.get("predictions", 0)
    hs_count   = counts.get("hotspots", 0)

    # locations
    if loc_count >= 5000:
        res.ok("locations row count",  "{:,} rows (>= 5,000 sample)".format(loc_count))
    elif loc_count > 0:
        res.warn("locations row count", "{:,} rows (< 5,000 -- sample may not be complete)".format(loc_count))
    else:
        res.fail("locations row count", "Table is empty -- run populate_db.py --sample first")

    # predictions
    if pred_count >= 5000:
        res.ok("predictions row count", "{:,} rows".format(pred_count))
    elif pred_count > 0:
        res.warn("predictions row count", "{:,} rows (< 5,000)".format(pred_count))
    else:
        res.fail("predictions row count", "Table is empty")

    # hotspots
    if hs_count == 100:
        res.ok("hotspots row count", "{} rows (expected 100)".format(hs_count))
    elif hs_count > 0:
        res.warn("hotspots row count", "{} rows (expected 100)".format(hs_count))
    else:
        res.fail("hotspots row count", "Table is empty")

    # Parity
    if loc_count > 0 and loc_count == pred_count:
        res.ok("locations == predictions (parity)", "{:,} rows each".format(loc_count))
    elif loc_count > 0 and pred_count > 0:
        res.warn("locations == predictions (parity)",
                 "loc={:,}, pred={:,} -- may be mid-insert".format(loc_count, pred_count))

    return loc_count, pred_count


# ===========================================================================
# CHECK 3 -- Feature reconstruction correctness (20 random rows)
# ===========================================================================
def check_3_feature_reconstruction(res, loc_count):
    print(_b("\n[ Check 3 ] Feature Reconstruction -- 20 Random Rows"))
    print(DASH)

    if loc_count < 20:
        res.skip("Feature reconstruction",
                 "Only {} rows in DB, need >= 20".format(loc_count))
        return

    # Load model
    try:
        import joblib
        model_path     = os.path.join(_ROOT, "models", "urbanlens_rf_deploy_model.pkl")
        feat_cols_path = os.path.join(_ROOT, "models", "urbanlens_feature_cols_final.pkl")
        model     = joblib.load(model_path)
        feat_cols = joblib.load(feat_cols_path)
        res.ok("Model loaded", "{}, {} trees".format(model.__class__.__name__,
                                                      model.n_estimators))
    except Exception as exc:
        res.fail("Model load", str(exc))
        return

    # Sample up to 200 prediction rows, then pick 20 randomly
    try:
        pred_resp = (
            _sb.table("predictions")
            .select("location_id, predicted_lst")
            .limit(200)
            .execute()
        )
        all_pred_rows = pred_resp.data or []
    except Exception as exc:
        res.fail("Fetch sample predictions", str(exc))
        return

    if not all_pred_rows:
        res.fail("Feature reconstruction", "predictions table returned no rows")
        return

    sample_rows = random.sample(all_pred_rows, min(20, len(all_pred_rows)))
    errors   = []
    max_diff = 0.0
    total    = 0

    for pr in sample_rows:
        loc_id     = pr["location_id"]
        stored_lst = float(pr["predicted_lst"])

        # Fetch location raw data
        try:
            loc_resp = (
                _sb.table("locations")
                .select(
                    "id, longitude, latitude, ndvi, ndbi, ndwi, "
                    "elevation, slope, population, landcover, actual_lst"
                )
                .eq("id", loc_id)
                .limit(1)
                .execute()
            )
            if not loc_resp.data:
                errors.append("id={}: not found in locations".format(loc_id))
                continue
            loc = dbu._row_to_loc_dict(loc_resp.data[0])
        except Exception as exc:
            errors.append("id={}: location fetch failed -- {}".format(loc_id, exc))
            continue

        # Reconstruct features
        try:
            X = dbu._build_feature_row(loc)
        except Exception as exc:
            errors.append("id={}: _build_feature_row failed -- {}".format(loc_id, exc))
            continue

        # Feature order check
        if list(X.columns) != dbu.EXPECTED_FEATURES:
            errors.append("id={}: feature order mismatch".format(loc_id))
            continue

        # Predict and compare
        recomputed = float(model.predict(X)[0])
        diff = abs(recomputed - stored_lst)
        max_diff = max(max_diff, diff)

        if diff > 0.05:   # tolerance: 0.05 degC
            errors.append(
                "id={}: stored={:.4f}, recomputed={:.4f}, diff={:.4f} degC".format(
                    loc_id, stored_lst, recomputed, diff)
            )
        total += 1

    label = "Feature reconstruction ({}/{} tested)".format(total, len(sample_rows))
    if errors:
        res.fail(label,
                 "{} mismatch(es): {}{}".format(
                     len(errors), errors[0],
                     " [+{} more]".format(len(errors) - 1) if len(errors) > 1 else ""))
    else:
        res.ok(label,
               "max |recomputed - stored| = {:.5f} degC  (threshold 0.05 degC)".format(
                   max_diff))


# ===========================================================================
# CHECK 4 -- db_utils function tests
# ===========================================================================
def check_4_db_utils(res, loc_count, pred_count):
    print(_b("\n[ Check 4 ] db_utils Function Tests"))
    print(DASH)

    if loc_count == 0:
        res.skip("All db_utils tests", "locations table is empty")
        return

    sample_loc_id = None

    # -- get_nearest_location -----------------------------------------------
    try:
        loc = dbu.get_nearest_location(SAMPLE_LON, SAMPLE_LAT)
        assert loc is not None,                    "returned None"
        assert "location_id" in loc,               "missing location_id key"
        assert "longitude"   in loc,               "missing longitude key"
        assert 73.7 <= loc["longitude"] <= 74.3,   \
            "lon={} outside Pune bounds".format(loc["longitude"])
        assert 18.3 <= loc["latitude"]  <= 18.7,   \
            "lat={} outside Pune bounds".format(loc["latitude"])
        res.ok("get_nearest_location(PMC centroid)",
               "id={}, lon={:.5f}, lat={:.5f}".format(
                   loc["location_id"], loc["longitude"], loc["latitude"]))
        sample_loc_id = loc["location_id"]
    except AssertionError as exc:
        res.fail("get_nearest_location", str(exc))
    except Exception as exc:
        res.fail("get_nearest_location", "Exception: {}".format(exc))

    # -- get_prediction -------------------------------------------------------
    if pred_count > 0:
        try:
            pr_resp = (_sb.table("predictions")
                       .select("location_id").limit(1).execute())
            test_loc_id = (pr_resp.data[0]["location_id"]
                           if pr_resp.data else sample_loc_id)
        except Exception:
            test_loc_id = sample_loc_id

        if test_loc_id is not None:
            try:
                pred = dbu.get_prediction(test_loc_id)
                assert "predicted_lst" in pred,    "missing predicted_lst"
                assert "from_cache"    in pred,    "missing from_cache"
                assert LST_MIN <= pred["predicted_lst"] <= LST_MAX, \
                    "predicted_lst={:.2f} outside [{}, {}]".format(
                        pred["predicted_lst"], LST_MIN, LST_MAX)
                cache_str = "cache hit" if pred["from_cache"] else "computed+stored"
                res.ok("get_prediction(existing location_id)",
                       "predicted_lst={:.2f} degC ({})".format(
                           pred["predicted_lst"], cache_str))
            except AssertionError as exc:
                res.fail("get_prediction", str(exc))
            except Exception as exc:
                res.fail("get_prediction", "Exception: {}".format(exc))
        else:
            res.skip("get_prediction", "no test location_id available")
    else:
        res.skip("get_prediction", "predictions table empty")

    # -- get_hotspots --------------------------------------------------------
    try:
        hs = dbu.get_hotspots(5)
        assert isinstance(hs, list),     "not a list"
        assert len(hs) > 0,              "empty list returned"
        first = hs[0]
        assert "location_id"   in first, "missing location_id"
        assert "predicted_lst" in first, "missing predicted_lst"
        assert "rank"          in first, "missing rank"
        assert LST_MIN <= first["predicted_lst"] <= LST_MAX, \
            "predicted_lst={:.2f} outside range".format(first["predicted_lst"])
        lsts = [h["predicted_lst"] for h in hs]
        assert lsts == sorted(lsts, reverse=True), "not sorted descending"
        res.ok("get_hotspots(5)",
               "{} rows, hottest={:.2f} degC (rank={})".format(
                   len(hs), first["predicted_lst"], first["rank"]))
    except AssertionError as exc:
        res.fail("get_hotspots", str(exc))
    except Exception as exc:
        res.fail("get_hotspots", "Exception: {}".format(exc))

    # -- log_simulation ------------------------------------------------------
    try:
        fake_result = {
            "baseline_LST_C":  38.5,
            "simulated_LST_C": 36.2,
            "change_C":        -2.3,
        }
        sim = dbu.log_simulation(
            location_id=None,
            changes={"NDVI": 0.6, "LC_30": 1},
            result=fake_result,
        )
        assert "simulation_id" in sim, "missing simulation_id"
        assert _approx_eq(sim["change_c"], -2.3, abs_tol=1e-5), \
            "change_c mismatch: {}".format(sim["change_c"])
        res.ok("log_simulation(synthetic)",
               "simulation_id={}, change_c={:.2f} degC".format(
                   sim["simulation_id"], sim["change_c"]))
    except AssertionError as exc:
        res.fail("log_simulation", str(exc))
    except Exception as exc:
        res.fail("log_simulation", "Exception: {}".format(exc))


# ===========================================================================
# CHECK 5 -- Error handling
# ===========================================================================
def check_5_error_handling(res):
    print(_b("\n[ Check 5 ] Error Handling"))
    print(DASH)

    BOGUS_ID = 99_999_999

    # get_prediction with non-existent id should raise ValueError
    try:
        dbu.get_prediction(BOGUS_ID)
        res.fail("get_prediction(bogus_id) raises ValueError",
                 "No exception was raised")
    except ValueError as exc:
        res.ok("get_prediction(bogus_id) raises ValueError", str(exc))
    except Exception as exc:
        res.fail("get_prediction(bogus_id) raises ValueError",
                 "Raised wrong type {}: {}".format(type(exc).__name__, exc))

    # get_explanation with non-existent id should raise ValueError
    try:
        dbu.get_explanation(BOGUS_ID)
        res.fail("get_explanation(bogus_id) raises ValueError",
                 "No exception was raised")
    except ValueError as exc:
        res.ok("get_explanation(bogus_id) raises ValueError", str(exc))
    except Exception as exc:
        res.fail("get_explanation(bogus_id) raises ValueError",
                 "Raised {}: {}".format(type(exc).__name__, exc))

    # get_nearest_location(0, 0) should NOT crash (returns row or None)
    try:
        result = dbu.get_nearest_location(0.0, 0.0)
        res.ok("get_nearest_location(0, 0) does not crash",
               "returned {}".format("row" if result else "None"))
    except Exception as exc:
        res.fail("get_nearest_location(0, 0) does not crash", str(exc))

    # log_simulation with missing result keys should raise KeyError
    try:
        dbu.log_simulation(None, {}, {"wrong_key": 1})
        res.fail("log_simulation(bad result) raises KeyError",
                 "No exception raised")
    except KeyError as exc:
        res.ok("log_simulation(bad result) raises KeyError", str(exc))
    except Exception as exc:
        res.fail("log_simulation(bad result) raises KeyError",
                 "Raised {}: {}".format(type(exc).__name__, exc))


# ===========================================================================
# CHECK 6 -- Performance timing
# ===========================================================================
def check_6_performance(res, loc_count, pred_count):
    print(_b("\n[ Check 6 ] Performance -- Response Times (network latency)"))
    print(DASH)
    print("  (Note: Supabase free-tier + network round-trip; local SQLite was <1 ms)")
    print()

    timings = {}
    N_ITERS = 3

    # -- get_nearest_location -----------------------------------------------
    if loc_count > 0:
        elapsed_list = []
        for _ in range(N_ITERS):
            t0 = time.perf_counter()
            try:
                dbu.get_nearest_location(SAMPLE_LON, SAMPLE_LAT)
            except Exception:
                pass
            elapsed_list.append((time.perf_counter() - t0) * 1000)
        avg_ms = sum(elapsed_list) / len(elapsed_list)
        timings["get_nearest_location"] = avg_ms
        label = "get_nearest_location  avg={:.0f} ms  (min={:.0f} ms, max={:.0f} ms)".format(
            avg_ms, min(elapsed_list), max(elapsed_list))
        if avg_ms < PERF_WARN_MS:
            res.ok(label)
        else:
            res.warn(label, ">{} ms -- consider server-side caching".format(PERF_WARN_MS))
    else:
        res.skip("get_nearest_location timing", "table empty")

    # -- get_prediction (cache hit) -----------------------------------------
    if pred_count > 0:
        try:
            pr_resp = (_sb.table("predictions").select("location_id").limit(1).execute())
            if pr_resp.data:
                cache_id = pr_resp.data[0]["location_id"]
                dbu.get_prediction(cache_id)   # warm up
                elapsed_list = []
                for _ in range(N_ITERS):
                    t0 = time.perf_counter()
                    dbu.get_prediction(cache_id)
                    elapsed_list.append((time.perf_counter() - t0) * 1000)
                avg_ms = sum(elapsed_list) / len(elapsed_list)
                timings["get_prediction (cache hit)"] = avg_ms
                label = "get_prediction (cache hit)  avg={:.0f} ms  (min={:.0f} ms, max={:.0f} ms)".format(
                    avg_ms, min(elapsed_list), max(elapsed_list))
                if avg_ms < PERF_WARN_MS:
                    res.ok(label)
                else:
                    res.warn(label, ">{} ms -- consider in-process cache".format(PERF_WARN_MS))
        except Exception as exc:
            res.warn("get_prediction timing", "Could not time: {}".format(exc))
    else:
        res.skip("get_prediction timing", "predictions table empty")

    # -- get_hotspots -------------------------------------------------------
    if pred_count > 0:
        elapsed_list = []
        for _ in range(N_ITERS):
            t0 = time.perf_counter()
            try:
                dbu.get_hotspots(20)
            except Exception:
                pass
            elapsed_list.append((time.perf_counter() - t0) * 1000)
        avg_ms = sum(elapsed_list) / len(elapsed_list)
        timings["get_hotspots(20)"] = avg_ms
        label = "get_hotspots(20)  avg={:.0f} ms  (min={:.0f} ms, max={:.0f} ms)".format(
            avg_ms, min(elapsed_list), max(elapsed_list))
        if avg_ms < PERF_WARN_MS:
            res.ok(label)
        else:
            res.warn(label, ">{} ms -- consider materialized view refresh".format(PERF_WARN_MS))
    else:
        res.skip("get_hotspots timing", "predictions table empty")

    print()
    print("  Response time summary:")
    for fn, ms in timings.items():
        bars = "#" * min(int(ms / 20), 40)
        flag = " <-- SLOW" if ms >= PERF_WARN_MS else ""
        print("    {:<40} {:>6.0f} ms  {}{}".format(fn, ms, bars, flag))
    print()
    slow = {k: v for k, v in timings.items() if v >= PERF_WARN_MS}
    if slow:
        print("  Caching recommendation:")
        print("  WARN  Functions over {} ms: {}".format(PERF_WARN_MS, list(slow.keys())))
        print("        Consider adding an in-process LRU cache (functools.lru_cache)")
        print("        or a Redis layer in front of the FastAPI endpoints.")
    else:
        print("  OK  All functions respond within {} ms.".format(PERF_WARN_MS))
        print("      Caching is optional for now; revisit after full 555k dataset load.")


# ===========================================================================
# Summary printer
# ===========================================================================
def _print_summary(res):
    n_pass = len(res.passed)
    n_fail = len(res.failed)
    n_warn = len(res.warned)
    total  = n_pass + n_fail

    print()
    print(_b(SEP))
    print(_b("  SUPABASE VERIFICATION REPORT -- SUMMARY"))
    print(DASH)
    print("  Total checks   : {}".format(total))
    print("  {}         : {}".format(_g("Passed"), n_pass))
    print("  {}         : {}".format(_r("Failed"), n_fail))
    print("  {}       : {}".format(_y("Warnings"), n_warn))
    print(DASH)

    if n_fail > 0:
        print(_b(_r("  FAILED CHECKS:")))
        for name, detail in res.failed:
            print("    {}  {}".format(_r("FAIL"), name))
            if detail:
                print("          {}".format(detail))
        print()

    if n_warn > 0:
        print(_b(_y("  WARNINGS (not failures):")))
        for name, detail in res.warned:
            print("    {}  {}".format(_y("WARN"), name))
            if detail:
                print("          {}".format(detail))
        print()

    print(_b(SEP))
    if res.all_passed:
        print(_b(_g("  RESULT:  ALL CHECKS PASSED -- Supabase backend is healthy")))
        if n_warn:
            print(_b(_y("           {} warning(s) above -- review before full dataset run".format(n_warn))))
    else:
        print(_b(_r("  RESULT:  {} CHECK(S) FAILED -- fix before running full dataset".format(n_fail))))
    print(_b(SEP))
    print()


# ===========================================================================
# Main
# ===========================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Supabase verification for UrbanLensAI (6 checks)."
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="Exit with code 1 if any check fails"
    )
    args = parser.parse_args()

    print()
    print(_b(SEP))
    print(_b(_c("  UrbanLensAI -- Supabase Health Verification")))
    print("  Target : {}".format(SUPABASE_URL))
    print(_b(SEP))

    res = R()

    try:
        check_1_schema(res)
        loc_count, pred_count = check_2_row_counts(res)
        check_3_feature_reconstruction(res, loc_count)
        check_4_db_utils(res, loc_count, pred_count)
        check_5_error_handling(res)
        check_6_performance(res, loc_count, pred_count)
    except KeyboardInterrupt:
        print("\n  Interrupted.")
    except Exception as exc:
        print(_r("\n  UNEXPECTED ERROR: {}".format(exc)))
        traceback.print_exc()
        res.fail("Verification runner", "Unhandled exception: {}".format(exc))

    _print_summary(res)

    if args.strict and not res.all_passed:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
