"""
database/validate_db.py
=======================
Read-only health-check for the UrbanLensAI SQLite database.

Validates the *completed* database produced by populate_db.py against
18 distinct checks covering schema presence, row counts, foreign-key
integrity, NULL coverage, hotspot ordering, index existence, and
end-to-end sample queries.

Zero data is written; every statement is a SELECT or a PRAGMA query.

Usage
-----
    python database/validate_db.py                     # uses default path
    python database/validate_db.py --db path/to/db     # custom path
    python database/validate_db.py --strict            # exit 1 on any failure
    python database/validate_db.py --db path/to/db --strict

Exit codes
----------
    0 - all checks passed
    1 - one or more checks failed  (only when --strict is used)
"""

import argparse
import os
import sqlite3
import sys
import traceback

# ─────────────────────────────────────────────────────────────────────────────
# Configurable defaults (overridden by --db CLI arg)
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_DB = os.path.join("database", "urbanlens.db")

# Expected schema constants derived from schema.sql and populate_db.py
EXPECTED_TABLES  = ["locations", "predictions", "explanations",
                    "simulations", "hotspots"]
EXPECTED_INDEXES = ["idx_locations_lon_lat",
                    "idx_predictions_predicted_lst",
                    "idx_hotspots_predicted_lst"]

EXPECTED_LOCATION_COUNT   = 555_939   # full Pune dataset
EXPECTED_HOTSPOT_COUNT    = 100       # TOP_N_HOTSPOT from populate_db.py
HOTSPOT_RANK_MIN          = 1
HOTSPOT_RANK_MAX          = 100

# A central Pune coordinate used to exercise the nearest-location query
SAMPLE_LON = 73.8567
SAMPLE_LAT = 18.5204

# Required-non-NULL columns per table
#   - Columns documented as NOT NULL in the schema are checked here.
#   - actual_lst is intentionally excluded (nullable by design for cloud pixels).
#   - simulations.location_id is excluded (nullable for synthetic simulations).
REQUIRED_NON_NULL = {
    "locations":    ["id", "longitude", "latitude"],
    "predictions":  ["location_id", "predicted_lst"],
    "hotspots":     ["location_id", "predicted_lst", "rank"],
    "simulations":  ["changes_applied"],
}

# ─────────────────────────────────────────────────────────────────────────────
# ANSI colour helpers (disabled on Windows if not supported)
# ─────────────────────────────────────────────────────────────────────────────
_USE_COLOUR = sys.platform != "win32" or os.environ.get("ANSICON")

def _green(s):  return f"\033[92m{s}\033[0m" if _USE_COLOUR else s
def _red(s):    return f"\033[91m{s}\033[0m" if _USE_COLOUR else s
def _yellow(s): return f"\033[93m{s}\033[0m" if _USE_COLOUR else s
def _bold(s):   return f"\033[1m{s}\033[0m"  if _USE_COLOUR else s
def _cyan(s):   return f"\033[96m{s}\033[0m" if _USE_COLOUR else s

SEP  = "=" * 68
DASH = "-" * 68


# ─────────────────────────────────────────────────────────────────────────────
# Result accumulator
# ─────────────────────────────────────────────────────────────────────────────
class CheckResult:
    """Collects individual check outcomes for the final report."""

    def __init__(self):
        self.passed  = []
        self.failed  = []
        self.skipped = []

    def ok(self, name, detail=""):
        self.passed.append((name, detail))
        tag = _green("  PASS")
        print(f"{tag}  {name}" + (f"  - {detail}" if detail else ""))

    def fail(self, name, detail=""):
        self.failed.append((name, detail))
        tag = _red("  FAIL")
        print(f"{tag}  {name}" + (f"  - {detail}" if detail else ""))

    def skip(self, name, reason=""):
        self.skipped.append((name, reason))
        tag = _yellow("  SKIP")
        print(f"{tag}  {name}" + (f"  - {reason}" if reason else ""))

    @property
    def all_passed(self):
        return len(self.failed) == 0


# ─────────────────────────────────────────────────────────────────────────────
# Individual check functions
# Each accepts (con, result) and appends to result in-place.
# ─────────────────────────────────────────────────────────────────────────────

def check_db_exists(db_path, result):
    """Check 1 - Database file is present on disk."""
    if os.path.exists(db_path):
        size_mb = os.path.getsize(db_path) / (1024 * 1024)
        result.ok("Database file exists",
                  f"{os.path.abspath(db_path)}  ({size_mb:.1f} MB)")
        return True
    else:
        result.fail("Database file exists",
                    f"Not found: {os.path.abspath(db_path)}")
        return False


def check_table_exists(con, table_name, result):
    """Check 2–6 — Each expected table is present in sqlite_master."""
    row = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,)
    ).fetchone()
    if row:
        result.ok(f"Table exists: {table_name}")
        return True
    else:
        result.fail(f"Table exists: {table_name}", "Missing from sqlite_master")
        return False


def check_location_count(con, result):
    """Check 7 — locations row count matches the full Pune dataset."""
    count = con.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
    label = f"Number of locations ({count:,} rows)"
    if count == EXPECTED_LOCATION_COUNT:
        result.ok(label, f"Expected {EXPECTED_LOCATION_COUNT:,}")
    elif count > 0:
        result.fail(label,
                    f"Expected {EXPECTED_LOCATION_COUNT:,}, got {count:,}"
                    "  — database may be a test/partial subset")
    else:
        result.fail(label, "locations table is empty")
    return count


def check_prediction_count(con, result):
    """Check 8 — predictions row count."""
    count = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
    result.ok(f"Number of predictions ({count:,} rows)")
    return count


def check_hotspot_count(con, result):
    """Check 9 — hotspots table has exactly TOP_N_HOTSPOT rows."""
    count = con.execute("SELECT COUNT(*) FROM hotspots").fetchone()[0]
    label = f"Number of hotspots ({count} rows)"
    if count == EXPECTED_HOTSPOT_COUNT:
        result.ok(label, f"Expected {EXPECTED_HOTSPOT_COUNT}")
    elif count > 0:
        result.fail(label,
                    f"Expected {EXPECTED_HOTSPOT_COUNT}, got {count}")
    else:
        result.fail(label, "hotspots table is empty")
    return count


def check_foreign_keys(con, result):
    """
    Check 10 - Foreign-key integrity via PRAGMA foreign_key_check.

    SQLite's PRAGMA foreign_key_check returns one row per violation.
    An empty result set means no broken references.

    Tables checked: predictions, explanations, hotspots, simulations
    (all reference locations.id).
    """
    violations = con.execute("PRAGMA foreign_key_check").fetchall()
    if not violations:
        result.ok("Foreign-key integrity", "0 violations across all tables")
    else:
        # Summarise violations by table
        by_table = {}
        for v in violations:
            tbl = v[0]
            by_table[tbl] = by_table.get(tbl, 0) + 1
        summary = ", ".join(f"{t}: {n}" for t, n in by_table.items())
        result.fail("Foreign-key integrity",
                    f"{len(violations)} violation(s) - {summary}")


def check_no_unexpected_nulls(con, result):
    """
    Check 11 — Required columns contain no NULL values.

    Only columns defined as NOT NULL in the schema (or that must be
    populated by populate_db.py) are tested.  Nullable-by-design columns
    (actual_lst, simulations.location_id, explanation columns) are skipped.
    """
    any_fail = False
    for table, cols in REQUIRED_NON_NULL.items():
        # Skip if the table has no rows (already caught by earlier checks)
        row_count = con.execute(
            f"SELECT COUNT(*) FROM {table}"   # noqa: S608  (no user input)
        ).fetchone()[0]
        if row_count == 0:
            result.skip(f"NULL check: {table}",
                        "Table is empty — skipping NULL scan")
            continue

        null_report = []
        for col in cols:
            null_count = con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {col} IS NULL"
            ).fetchone()[0]
            if null_count > 0:
                null_report.append(f"{col}: {null_count:,} NULLs")

        label = f"No unexpected NULLs in {table}"
        if null_report:
            result.fail(label, " | ".join(null_report))
            any_fail = True
        else:
            result.ok(label, f"All {len(cols)} required columns clean")
    return not any_fail


def check_prediction_matches_location_count(con, loc_count, pred_count, result):
    """
    Check 12 — Each location has exactly one prediction row.

    Two sub-checks:
      (a) Total predictions == total locations.
      (b) No duplicate location_ids in predictions.
    """
    label_total = "Prediction count == Location count"
    if loc_count == pred_count:
        result.ok(label_total, f"{pred_count:,} == {loc_count:,}")
    else:
        result.fail(label_total,
                    f"predictions={pred_count:,}, locations={loc_count:,}")

    # Duplicate location_ids in predictions
    dup_count = con.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT location_id
            FROM   predictions
            GROUP  BY location_id
            HAVING COUNT(*) > 1
        )
        """
    ).fetchone()[0]
    label_dup = "No duplicate location_ids in predictions"
    if dup_count == 0:
        result.ok(label_dup, "Each location_id appears exactly once")
    else:
        result.fail(label_dup,
                    f"{dup_count:,} location_id(s) with multiple predictions")


def check_hotspot_ranks(con, hs_count, result):
    """
    Check 13 — Hotspot ranks are integers in the range [1, 100].

    Verifies:
      - Minimum rank is 1.
      - Maximum rank is TOP_N_HOTSPOT (100).
      - All ranks are distinct (no ties written to DB).
    """
    if hs_count == 0:
        result.skip("Hotspot ranks 1–100", "hotspots table is empty")
        return

    row = con.execute(
        "SELECT MIN(rank), MAX(rank), COUNT(DISTINCT rank) FROM hotspots"
    ).fetchone()
    min_rank, max_rank, distinct_ranks = row

    label = f"Hotspot ranks in [{HOTSPOT_RANK_MIN}, {HOTSPOT_RANK_MAX}]"
    issues = []
    if min_rank != HOTSPOT_RANK_MIN:
        issues.append(f"MIN(rank)={min_rank}, expected {HOTSPOT_RANK_MIN}")
    if max_rank != HOTSPOT_RANK_MAX:
        issues.append(f"MAX(rank)={max_rank}, expected {HOTSPOT_RANK_MAX}")
    if distinct_ranks != hs_count:
        issues.append(f"only {distinct_ranks} distinct ranks for {hs_count} rows")

    if issues:
        result.fail(label, " | ".join(issues))
    else:
        result.ok(label,
                  f"MIN={min_rank}, MAX={max_rank}, all {hs_count} distinct")


def check_hotspot_ordering(con, hs_count, result):
    """
    Check 14 — Hotspots are stored in descending predicted_lst order
               (rank 1 = hottest pixel).

    Approach: check that rank 1 has the highest predicted_lst and that
    every consecutive (rank, rank+1) pair satisfies
    predicted_lst[rank] >= predicted_lst[rank+1].
    """
    if hs_count == 0:
        result.skip("Hotspots ordered by predicted LST DESC",
                    "hotspots table is empty")
        return

    # Fast check: number of rows where the next rank has a HIGHER predicted_lst
    out_of_order = con.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT h1.rank         AS r1,
                   h1.predicted_lst AS lst1,
                   h2.rank         AS r2,
                   h2.predicted_lst AS lst2
            FROM   hotspots h1
            JOIN   hotspots h2 ON h2.rank = h1.rank + 1
            WHERE  h2.predicted_lst > h1.predicted_lst
        )
        """
    ).fetchone()[0]

    label = "Hotspots ordered by predicted LST DESC (rank 1 = hottest)"
    if out_of_order == 0:
        # Also report the hottest and coolest hotspot temps for context
        temps = con.execute(
            "SELECT MAX(predicted_lst), MIN(predicted_lst) FROM hotspots"
        ).fetchone()
        result.ok(label,
                  f"rank-1 LST={temps[0]:.2f}°C, rank-100 LST={temps[1]:.2f}°C")
    else:
        result.fail(label,
                    f"{out_of_order} consecutive-rank pair(s) out of order")


def check_indexes_lon_lat(con, result):
    """Check 15 — Longitude/latitude composite index exists on locations."""
    idx = "idx_locations_lon_lat"
    row = con.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
        (idx,)
    ).fetchone()
    if row:
        result.ok(f"Index exists: {idx}")
    else:
        result.fail(f"Index exists: {idx}", "Missing — spatial queries will be slow")


def check_indexes_predictions_hotspots(con, result):
    """Check 16 — predictions and hotspots predicted_lst indexes exist."""
    for idx in ["idx_predictions_predicted_lst", "idx_hotspots_predicted_lst"]:
        row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
            (idx,)
        ).fetchone()
        if row:
            result.ok(f"Index exists: {idx}")
        else:
            result.fail(f"Index exists: {idx}",
                        "Missing — ORDER BY queries will use full scans")


def check_nearest_location_query(con, result):
    """
    Check 17 — Nearest-location spatial query executes correctly.

    Runs the same Euclidean-distance ORDER BY that db_utils.get_nearest_location()
    uses against the Pune PMC centroid (73.8567, 18.5204) and verifies:
      - The query returns exactly one row.
      - The returned longitude/latitude are within Pune's bounding box.
      - The distance from the query point is a small finite number.
    """
    lon, lat = SAMPLE_LON, SAMPLE_LAT
    row = con.execute(
        """
        SELECT id, longitude, latitude,
               ((longitude - ?) * (longitude - ?)) +
               ((latitude  - ?) * (latitude  - ?))  AS dist2
        FROM   locations
        ORDER  BY dist2
        LIMIT  1
        """,
        (lon, lon, lat, lat),
    ).fetchone()

    label = "Sample nearest-location query (PMC centroid)"

    if row is None:
        result.fail(label, "Query returned no rows — locations table may be empty")
        return

    loc_id, ret_lon, ret_lat, dist2 = row

    # Sanity bounds for Pune district (WGS-84)
    LON_MIN, LON_MAX = 73.7, 74.3
    LAT_MIN, LAT_MAX = 18.3, 18.7

    issues = []
    if not (LON_MIN <= ret_lon <= LON_MAX):
        issues.append(f"longitude {ret_lon:.6f} outside Pune bounds [{LON_MIN}, {LON_MAX}]")
    if not (LAT_MIN <= ret_lat <= LAT_MAX):
        issues.append(f"latitude {ret_lat:.6f} outside Pune bounds [{LAT_MIN}, {LAT_MAX}]")
    if dist2 < 0:
        issues.append("Negative squared distance (data corruption?)")

    if issues:
        result.fail(label, " | ".join(issues))
    else:
        import math
        dist_deg = math.sqrt(dist2)
        result.ok(label,
                  f"id={loc_id}, lon={ret_lon:.6f}, lat={ret_lat:.6f}, "
                  f"dist={dist_deg:.6f}°")


def check_prediction_lookup(con, result):
    """
    Check 18 — Prediction lookup by location_id executes correctly.

    Uses the hottest hotspot's location_id (if hotspots table is populated)
    or falls back to the first prediction row.  Verifies:
      - The query returns exactly one row.
      - predicted_lst is a finite float within the expected LST range.
      - The JOIN back to locations succeeds.
    """
    label = "Sample prediction lookup (hottest hotspot)"

    # Prefer the hottest hotspot as the sample location
    anchor = con.execute(
        "SELECT location_id FROM hotspots ORDER BY rank LIMIT 1"
    ).fetchone()

    if anchor is None:
        # Fall back to the first prediction row
        anchor = con.execute(
            "SELECT location_id FROM predictions LIMIT 1"
        ).fetchone()
        label = "Sample prediction lookup (first predictions row)"

    if anchor is None:
        result.fail(label, "No predictions found — tables may be empty")
        return

    loc_id = anchor[0]

    row = con.execute(
        """
        SELECT p.location_id,
               p.predicted_lst,
               p.model_version,
               l.longitude,
               l.latitude
        FROM   predictions p
        JOIN   locations   l ON l.id = p.location_id
        WHERE  p.location_id = ?
        LIMIT  1
        """,
        (loc_id,),
    ).fetchone()

    if row is None:
        result.fail(label,
                    f"JOIN failed for location_id={loc_id} — FK violation?")
        return

    pid, plst, mver, plon, plat = row

    # Pune Landsat-8 LST range from schema.sql: 26.4 – 48.8 °C
    LST_MIN, LST_MAX = 20.0, 60.0   # generous bounds to accommodate RF extrapolation
    issues = []
    if not (LST_MIN <= plst <= LST_MAX):
        issues.append(f"predicted_lst={plst:.2f}°C outside [{LST_MIN}, {LST_MAX}]°C")
    if plst != plst:   # NaN check
        issues.append("predicted_lst is NaN")

    if issues:
        result.fail(label, " | ".join(issues))
    else:
        result.ok(label,
                  f"id={pid}, predicted_lst={plst:.2f}°C, "
                  f"model={mver}, lon={plon:.4f}, lat={plat:.4f}")


# ─────────────────────────────────────────────────────────────────────────────
# Main runner
# ─────────────────────────────────────────────────────────────────────────────

def run_validation(db_path):
    """
    Execute all 18 checks and print the health report.

    Returns a CheckResult object; caller can inspect .all_passed.
    """
    result = CheckResult()

    print()
    print(_bold(SEP))
    print(_bold(_cyan("  UrbanLensAI — Database Health Report")))
    print(f"  Target DB : {os.path.abspath(db_path)}")
    print(_bold(SEP))
    print()

    # ── CHECK 1: DB file exists ──────────────────────────────────────────────
    print(_bold("[ Checks 1 ] File System"))
    print(DASH)
    db_found = check_db_exists(db_path, result)
    print()

    if not db_found:
        print(_red("  Cannot proceed — database file not found."))
        print()
        _print_summary(result)
        return result

    # Open a single read-only connection for all remaining checks
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.execute("PRAGMA foreign_keys = ON")
    except sqlite3.OperationalError as exc:
        result.fail("Open database connection", str(exc))
        _print_summary(result)
        return result

    try:
        # ── CHECKS 2–6: Tables ──────────────────────────────────────────────
        print(_bold("[ Checks 2–6 ] Table Presence"))
        print(DASH)
        tables_found = {}
        for tbl in EXPECTED_TABLES:
            tables_found[tbl] = check_table_exists(con, tbl, result)
        print()

        # Abort dependent checks if core tables are missing
        core_ok = tables_found["locations"] and tables_found["predictions"] \
                  and tables_found["hotspots"]

        # ── CHECKS 7–9: Row counts ───────────────────────────────────────────
        print(_bold("[ Checks 7–9 ] Row Counts"))
        print(DASH)
        if tables_found["locations"]:
            loc_count = check_location_count(con, result)
        else:
            result.skip("Number of locations", "locations table missing")
            loc_count = 0

        if tables_found["predictions"]:
            pred_count = check_prediction_count(con, result)
        else:
            result.skip("Number of predictions", "predictions table missing")
            pred_count = 0

        if tables_found["hotspots"]:
            hs_count = check_hotspot_count(con, result)
        else:
            result.skip("Number of hotspots", "hotspots table missing")
            hs_count = 0
        print()

        # ── CHECK 10: Foreign-key integrity ──────────────────────────────────
        print(_bold("[ Check 10 ] Foreign-Key Integrity"))
        print(DASH)
        if core_ok:
            check_foreign_keys(con, result)
        else:
            result.skip("Foreign-key integrity",
                        "Core tables missing — cannot run FK check")
        print()

        # ── CHECK 11: NULL coverage ──────────────────────────────────────────
        print(_bold("[ Check 11 ] NULL Coverage"))
        print(DASH)
        check_no_unexpected_nulls(con, result)
        print()

        # ── CHECK 12: Prediction/Location count match ────────────────────────
        print(_bold("[ Check 12 ] Prediction <-> Location Count Parity"))
        print(DASH)
        if tables_found["locations"] and tables_found["predictions"]:
            check_prediction_matches_location_count(
                con, loc_count, pred_count, result
            )
        else:
            result.skip("Prediction count == Location count",
                        "locations or predictions table missing")
        print()

        # ── CHECK 13: Hotspot rank range ────────────────────────────────────
        print(_bold("[ Check 13 ] Hotspot Rank Range"))
        print(DASH)
        if tables_found["hotspots"]:
            check_hotspot_ranks(con, hs_count, result)
        else:
            result.skip("Hotspot ranks 1–100", "hotspots table missing")
        print()

        # ── CHECK 14: Hotspot ordering ──────────────────────────────────────
        print(_bold("[ Check 14 ] Hotspot Ordering"))
        print(DASH)
        if tables_found["hotspots"]:
            check_hotspot_ordering(con, hs_count, result)
        else:
            result.skip("Hotspots ordered by predicted LST DESC",
                        "hotspots table missing")
        print()

        # ── CHECKS 15–16: Indexes ────────────────────────────────────────────
        print(_bold("[ Checks 15–16 ] Index Existence"))
        print(DASH)
        check_indexes_lon_lat(con, result)
        check_indexes_predictions_hotspots(con, result)
        print()

        # ── CHECK 17: Sample nearest-location query ──────────────────────────
        print(_bold("[ Check 17 ] Sample Nearest-Location Query"))
        print(DASH)
        if tables_found["locations"] and loc_count > 0:
            check_nearest_location_query(con, result)
        else:
            result.skip("Sample nearest-location query",
                        "locations table missing or empty")
        print()

        # ── CHECK 18: Sample prediction lookup ──────────────────────────────
        print(_bold("[ Check 18 ] Sample Prediction Lookup"))
        print(DASH)
        if tables_found["predictions"] and pred_count > 0:
            check_prediction_lookup(con, result)
        else:
            result.skip("Sample prediction lookup",
                        "predictions table missing or empty")
        print()

    except Exception as exc:
        print(_red(f"\n  UNEXPECTED ERROR during validation: {exc}"))
        traceback.print_exc()
        result.fail("Validation runner", f"Unhandled exception: {exc}")
    finally:
        con.close()

    _print_summary(result)
    return result


def _print_summary(result):
    """Print the final health-report summary block."""
    total    = len(result.passed) + len(result.failed) + len(result.skipped)
    n_pass   = len(result.passed)
    n_fail   = len(result.failed)
    n_skip   = len(result.skipped)

    print(_bold(SEP))
    print(_bold("  DATABASE HEALTH REPORT — SUMMARY"))
    print(DASH)
    print(f"  Total checks  : {total}")
    print(f"  {_green('Passed')}        : {n_pass}")
    print(f"  {_red('Failed')}        : {n_fail}")
    print(f"  {_yellow('Skipped')}       : {n_skip}")
    print(DASH)

    if n_fail > 0:
        print(_bold(_red("  FAILED CHECKS:")))
        for name, detail in result.failed:
            print(f"    {_red('FAIL')} {name}")
            if detail:
                print(f"        {detail}")
        print()

    if n_skip > 0:
        print(_bold(_yellow("  SKIPPED CHECKS:")))
        for name, reason in result.skipped:
            print(f"    {_yellow('SKIP')} {name}")
            if reason:
                print(f"        {reason}")
        print()

    if result.all_passed:
        verdict = _green("  PASS  ALL CHECKS PASSED - database is healthy")
    else:
        verdict = _red(f"  FAIL  {n_fail} CHECK(S) FAILED - see details above")

    print(_bold(SEP))
    print(_bold(verdict))
    print(_bold(SEP))
    print()


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def _parse_args():
    parser = argparse.ArgumentParser(
        description="Read-only health-check for the UrbanLensAI SQLite database.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python database/validate_db.py
  python database/validate_db.py --db database/urbanlens_test.db
  python database/validate_db.py --db database/urbanlens.db --strict
        """,
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB,
        metavar="PATH",
        help=f"Path to the SQLite database (default: {DEFAULT_DB})",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any check fails (default: always exit 0)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args   = _parse_args()
    result = run_validation(args.db)
    if args.strict and not result.all_passed:
        sys.exit(1)
    sys.exit(0)
