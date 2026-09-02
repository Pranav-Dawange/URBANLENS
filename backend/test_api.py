"""
backend/test_api.py
===================
End-to-end integration test for the UrbanLensAI FastAPI backend.

Sends real HTTP requests to every implemented endpoint and prints the
complete, unmodified API responses so you can verify them live during
a demo or viva.

Usage
-----
Terminal 1 (start the server):
    cd d:\\Bhavik\\VIT\\UrbanLensAI
    uvicorn backend.main:app --reload

Terminal 2 (run this script):
    cd d:\\Bhavik\\VIT\\UrbanLensAI
    python backend/test_api.py

Exit codes
----------
    0   All critical tests received the expected HTTP status codes.
    1   One or more critical tests failed (unexpected status code) OR
        the server could not be reached at all.

Notes
-----
* The SHAP explain test (Test 3) may take 5-10 seconds on the first
  call while shap.TreeExplainer is built in the background.
* All output is the real, live response from the running API — nothing
  is faked or mocked.
"""

import json
import sys

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_URL = "http://127.0.0.1:8000"
TIMEOUT  = 120   # seconds — generous for the first /explain call (SHAP build)

# Track whether any critical test failed so we can set the exit code.
_failures = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _separator(title: str) -> None:
    """Print a clearly visible section header."""
    print()
    print("=" * 60)
    print(f"  {title}")
    print("=" * 60)


def _print_response(r: requests.Response) -> None:
    """Print HTTP status and the full, pretty-printed JSON body."""
    print(f"  HTTP Status : {r.status_code} {r.reason}")
    try:
        body = r.json()
        print("  Response    :")
        print(json.dumps(body, indent=4))
    except ValueError:
        # Server returned non-JSON (e.g. 500 HTML error page)
        print(f"  Response    : (non-JSON) {r.text[:500]}")


def _assert_status(
    r: requests.Response,
    expected: int,
    label: str,
    critical: bool = True,
) -> bool:
    """
    Compare the actual HTTP status against the expected value.

    Prints PASS / FAIL clearly.  If the test is critical and fails,
    increments the global failure counter so the process exits with
    code 1 at the end.
    """
    global _failures
    if r.status_code == expected:
        print(f"\n  [PASS] {label} (HTTP {r.status_code} as expected)")
        return True
    else:
        mark = "[FAIL]" if critical else "[WARN]"
        print(
            f"\n  {mark} {label} "
            f"(expected HTTP {expected}, got HTTP {r.status_code})"
        )
        if critical:
            _failures += 1
        return False


# ---------------------------------------------------------------------------
# Test execution
# ---------------------------------------------------------------------------
def main() -> None:
    global _failures

    # ------------------------------------------------------------------
    # Connectivity pre-check — fail fast if the server is not running.
    # ------------------------------------------------------------------
    print()
    print("UrbanLensAI API Integration Tests")
    print(f"Target : {BASE_URL}")
    print("-" * 60)

    try:
        requests.get(f"{BASE_URL}/health", timeout=5)
    except requests.exceptions.ConnectionError:
        print(
            "\n  ERROR: Cannot reach the server at "
            f"{BASE_URL}\n"
            "\n  Make sure uvicorn is running:"
            "\n      uvicorn backend.main:app --reload\n"
        )
        sys.exit(1)

    # ==================================================================
    # TEST 1 — HEALTH
    # ==================================================================
    _separator("TEST 1 — HEALTH")
    print(f"  GET {BASE_URL}/health\n")

    r = requests.get(f"{BASE_URL}/health", timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 200, "GET /health returns 200")

    # ==================================================================
    # TEST 2 — PREDICT
    # ==================================================================
    _separator("TEST 2 — PREDICT")
    params = {"lon": 73.8567, "lat": 18.5204}
    print(f"  GET {BASE_URL}/predict")
    print(f"  Params : {params}\n")

    r = requests.get(f"{BASE_URL}/predict", params=params, timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 200, "GET /predict returns 200 for valid Pune coords")

    # ==================================================================
    # TEST 3 — EXPLAIN
    # ==================================================================
    _separator("TEST 3 — EXPLAIN")
    params = {"lon": 73.8567, "lat": 18.5204}
    print(f"  GET {BASE_URL}/explain")
    print(f"  Params : {params}")
    print("  (Note: first call builds SHAP TreeExplainer — may take 5-10s)\n")

    r = requests.get(f"{BASE_URL}/explain", params=params, timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 200, "GET /explain returns 200 for valid Pune coords")

    # ==================================================================
    # TEST 4 — HOTSPOTS
    # ==================================================================
    _separator("TEST 4 — HOTSPOTS")
    params = {"n": 5}
    print(f"  GET {BASE_URL}/hotspots")
    print(f"  Params : {params}\n")

    r = requests.get(f"{BASE_URL}/hotspots", params=params, timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 200, "GET /hotspots?n=5 returns 200")

    # Extra check: verify the list is sorted (rank 1 is hottest)
    if r.status_code == 200:
        spots = r.json()
        if len(spots) >= 2:
            lst_values = [s["predicted_lst_c"] for s in spots]
            sorted_desc = all(
                lst_values[i] >= lst_values[i + 1]
                for i in range(len(lst_values) - 1)
            )
            order_label = "descending [OK]" if sorted_desc else "NOT descending [FAIL]"
            print(f"\n  Rank order check : hotspots sorted {order_label}")

    # ==================================================================
    # TEST 5 — SIMULATION
    # ==================================================================
    _separator("TEST 5 — SIMULATION")
    payload = {
        "longitude": 73.8567,
        "latitude":  18.5204,
        "changes":   {"NDVI": 0.65},
    }
    print(f"  POST {BASE_URL}/simulate")
    print(f"  Body :\n{json.dumps(payload, indent=4)}\n")

    r = requests.post(f"{BASE_URL}/simulate", json=payload, timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 200, "POST /simulate returns 200 for greening scenario")

    if r.status_code == 200:
        body = r.json()
        delta = body.get("change_C", 0)
        direction = "cooling (down)" if delta < 0 else ("warming (up)" if delta > 0 else "no change")
        print(f"\n  delta_T = {delta:+.2f} deg C  ({direction})")

    # ==================================================================
    # TEST 6 — OUT-OF-BOUNDS COORDINATES
    # ==================================================================
    _separator("TEST 6 — OUT OF BOUNDS")
    params = {"lon": 70.0, "lat": 10.0}
    print(f"  GET {BASE_URL}/predict")
    print(f"  Params   : {params}")
    print("  Expected : HTTP 400 (coordinates outside Pune study area)\n")

    r = requests.get(f"{BASE_URL}/predict", params=params, timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 400, "GET /predict with out-of-bounds coords returns 400")

    # ==================================================================
    # TEST 7 — MALFORMED REQUEST (missing lon)
    # ==================================================================
    _separator("TEST 7 — MALFORMED REQUEST (lat only, no lon)")
    params = {"lat": 18.5204}   # lon deliberately omitted
    print(f"  GET {BASE_URL}/predict")
    print(f"  Params   : {params}")
    print("  Expected : HTTP 422 (lon is required)\n")

    r = requests.get(f"{BASE_URL}/predict", params=params, timeout=TIMEOUT)
    _print_response(r)
    _assert_status(r, 422, "GET /predict with missing lon returns 422")

    # ==================================================================
    # Final summary
    # ==================================================================
    print()
    print("=" * 60)
    if _failures == 0:
        print("  ALL TESTS PASSED")
    else:
        print(f"  {_failures} CRITICAL TEST(S) FAILED -- see output above")
    print("=" * 60)
    print()

    sys.exit(0 if _failures == 0 else 1)


if __name__ == "__main__":
    main()
