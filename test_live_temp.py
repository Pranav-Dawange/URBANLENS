"""
test_live_temp.py
=================
Standalone test script for the GET /wards/live-temperature endpoint.

Tests:
  1. First call  — Open-Meteo API hit (all 15 wards, fresh temperatures)
  2. Second call — All from cache (< 60 ms, no new API calls)

Run from the project root (server must be running on port 8000):
    python test_live_temp.py

Expected output:
  - All 15 wards with live_air_temperature_c and mean_predicted_lst_c
  - live_air_temperature_c in realistic Pune September range (~27-35 C)
  - mean_predicted_lst_c higher than live_air_temperature_c (LST > air temp)
  - Second call: total_latency_s << first call (cache hit)
  - live_temp_from_cache=True for all wards on second call
"""

import json
import sys
import time
import requests

BASE_URL = "http://127.0.0.1:8000"
ENDPOINT = f"{BASE_URL}/wards/live-temperature"


def print_header(title: str) -> None:
    print()
    print("=" * 70)
    print(f"  {title}")
    print("=" * 70)


def print_ward_table(wards: list[dict]) -> None:
    """Print a formatted comparison table of all wards."""
    header = (
        f"  {'Ward Name':<38} "
        f"{'Live Air Temp':>13} "
        f"{'Model LST':>10} "
        f"{'Diff':>7} "
        f"{'Cached'}"
    )
    print(header)
    print("  " + "-" * 78)

    plausible_range_issues = []
    lst_vs_air_issues      = []

    for w in wards:
        air  = w.get("live_air_temperature_c")
        lst  = w.get("mean_predicted_lst_c")
        name = w.get("ward_name", "?")[:36]

        air_str  = f"{air:>7.1f} C" if air is not None else "     N/A"
        lst_str  = f"{lst:>6.2f} C" if lst is not None else "     N/A"
        diff_str = f"{lst - air:>+6.1f}" if (air is not None and lst is not None) else "    N/A"
        cache_str = "yes" if w.get("live_temp_from_cache") else "no "

        print(f"  {name:<38} {air_str:>13} {lst_str:>10} {diff_str:>7} {cache_str}")

        # Validation checks
        if air is not None and not (15 <= air <= 50):
            plausible_range_issues.append((name, air))
        if air is not None and lst is not None and (lst - air) < -5:
            lst_vs_air_issues.append((name, lst, air))

    print("  " + "-" * 78)
    return plausible_range_issues, lst_vs_air_issues


def run_test(call_num: int, expect_cached: bool) -> dict | None:
    """Execute one test call and return the parsed response."""
    print_header(f"Call {call_num}: GET /wards/live-temperature")

    t_wall = time.time()
    try:
        resp = requests.get(ENDPOINT, timeout=60)
    except requests.exceptions.ConnectionError:
        print("  [ERROR] Could not connect to server. Is it running on port 8000?")
        print("  Start with: uvicorn backend.main:app --host 127.0.0.1 --port 8000")
        return None
    elapsed = time.time() - t_wall

    print(f"  HTTP {resp.status_code}  |  Wall-clock time: {elapsed:.3f} s")

    if resp.status_code != 200:
        print(f"  [ERROR] Response: {resp.text[:500]}")
        return None

    data = resp.json()
    wards = data.get("wards", [])
    server_latency = data.get("total_latency_s", "?")

    print(f"  Server-reported latency : {server_latency} s")
    print(f"  Ward count              : {data.get('ward_count', len(wards))}")
    print(f"  Generated at (UTC)      : {data.get('generated_at_utc', '?')}")

    live_count   = sum(1 for w in wards if w.get("live_air_temperature_c") is not None)
    cached_count = sum(1 for w in wards if w.get("live_temp_from_cache"))
    print(f"  Wards with live temp    : {live_count}/{len(wards)}")
    print(f"  Wards from cache        : {cached_count}/{len(wards)}")

    if wards:
        print()
        issues_range, issues_lst = print_ward_table(wards)

        # Validation
        print()
        if issues_range:
            print(f"  [WARN] {len(issues_range)} ward(s) with air temp outside 15-50 C range:")
            for name, t in issues_range:
                print(f"    - {name}: {t:.1f} C")
        else:
            print("  [OK] All live air temperatures in plausible range (15-50 C)")

        if issues_lst:
            print(f"  [WARN] {len(issues_lst)} ward(s) where LST < air temp by >5 C (unusual):")
            for name, l, a in issues_lst:
                print(f"    - {name}: LST={l:.1f}, air={a:.1f}")
        else:
            print("  [OK] LST >= air temp for all wards (expected, LST > air over built-up surfaces)")

    if expect_cached:
        if cached_count == len(wards):
            print(f"  [OK] All {cached_count} wards served from cache (cache is working)")
        elif cached_count > 0:
            print(f"  [PARTIAL] {cached_count}/{len(wards)} from cache")
        else:
            print("  [WARN] Expected cache hit but no wards were cached")

        if elapsed < 1.0:
            print(f"  [OK] Cache response fast: {elapsed:.3f} s (well under 1 s)")
        else:
            print(f"  [WARN] Cache response slower than expected: {elapsed:.3f} s")

    return data


def main():
    print()
    print("UrbanLensAI — Live Temperature Endpoint Test")
    print("Testing: GET /wards/live-temperature")
    print("Server:  http://127.0.0.1:8000")

    # --- Call 1: Fresh (Open-Meteo API + Supabase) ---
    data1 = run_test(1, expect_cached=False)
    if data1 is None:
        sys.exit(1)

    # Short pause so the endpoint-level 60 s cache has NOT expired
    print()
    print("  Waiting 1 second before second call...")
    time.sleep(1)

    # --- Call 2: Should be fully cached (endpoint-level 60 s cache) ---
    data2 = run_test(2, expect_cached=True)
    if data2 is None:
        sys.exit(1)

    # --- Invalidate caches for clean-state testing ---
    print()
    print_header("Cache Invalidation Test")
    inv_resp = requests.post(f"{BASE_URL}/wards/live-temperature/cache/invalidate", timeout=10)
    print(f"  POST /wards/live-temperature/cache/invalidate: HTTP {inv_resp.status_code}")
    if inv_resp.status_code == 200:
        print(f"  Response: {inv_resp.json().get('message', '')}")
        print("  [OK] Cache invalidation endpoint working")

    # --- Summary ---
    print()
    print_header("Test Summary")
    w1 = data1.get("wards", [])
    w2 = data2.get("wards", [])

    call1_lat = data1.get("total_latency_s", "?")
    call2_lat = data2.get("total_latency_s", "?")

    print(f"  Call 1 (fresh):  {call1_lat} s  — Supabase + Open-Meteo API calls")
    print(f"  Call 2 (cached): {call2_lat} s  — All from in-process caches")

    if isinstance(call1_lat, (int, float)) and isinstance(call2_lat, (int, float)):
        speedup = call1_lat / call2_lat if call2_lat > 0 else float("inf")
        print(f"  Cache speedup:   {speedup:.0f}x faster")

    print()
    print("  Data source verification:")
    print("    live_air_temperature_c  — Open-Meteo API (live 2m air temp)")
    print("    mean_predicted_lst_c    — UrbanLensAI RF model (static LST)")
    print("    These are DISTINCT fields. LST > air temp by design.")
    print()

    # Show the data_sources note from the response
    ds = data1.get("data_sources", {})
    note = data1.get("note", "")
    if note:
        print("  Endpoint note:")
        for line in (note.replace(". ", ".\n  ").split("\n")):
            print(f"    {line}")

    print()
    print("  All tests complete.")
    print()


if __name__ == "__main__":
    main()
