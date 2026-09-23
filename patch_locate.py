"""
Patch backend/main.py to add nearest-ward fallback in /wards/locate endpoint.
"""
import re

path = "backend/main.py"
with open(path, "r", encoding="utf-8") as f:
    content = f.read()

OLD = '''\r
    return {\r\n        "found":   False,\r\n        "message": "Outside PMC ward boundaries",\r\n    }\r\n\r\n\r\n# -----------------------------------------------------------------------\r\n# WARD GEOJSON ENDPOINT'''

# Let's find what's actually between the for-loop and the next section
import re

# Find the exact text we want to replace
target = '    return {\r\n        "found":   False,\r\n        "message": "Outside PMC ward boundaries",\r\n    }\r\n\r\n\r\n# -----------------------------------------------------------------------\r\n# WARD GEOJSON ENDPOINT'

replacement = '''    # ── Nearest-ward fallback ─────────────────────────────────────────────────
    # Many hotspot grid points (especially the high-LST cluster around lat~18.41)
    # fall just outside the PMC ward polygon boundaries (< 3.5 km away) due to
    # minor gaps/oversimplification in the source GeoJSON.  Rather than returning
    # "Outside PMC ward boundaries" for all of them, we snap to the nearest ward
    # if it is within NEAREST_WARD_THRESHOLD_DEG degrees (~3.5 km at this latitude).
    # The ward_name is prefixed with "~" to indicate it is an approximation.
    NEAREST_WARD_THRESHOLD_DEG = 0.032  # approx 3.5 km at Pune latitude

    nearest_ward = min(wards, key=lambda w: w["geom"].distance(pt))
    dist = nearest_ward["geom"].distance(pt)

    if dist <= NEAREST_WARD_THRESHOLD_DEG:
        return {
            "found":        True,
            "ward_id":      nearest_ward["ward_id"],
            "ward_name":    f"~{nearest_ward['ward_name']}",
            "approximate":  True,
            "distance_deg": round(dist, 6),
        }

    return {
        "found":   False,
        "message": "Outside PMC ward boundaries",
    }


# -----------------------------------------------------------------------
# WARD GEOJSON ENDPOINT'''

if target in content:
    new_content = content.replace(target, replacement, 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(new_content)
    print("SUCCESS: Patched /wards/locate with nearest-ward fallback.")
else:
    # Try with \n only
    target2 = target.replace('\r\n', '\n')
    if target2 in content:
        new_content = content.replace(target2, replacement.replace('\r\n', '\n'), 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(new_content)
        print("SUCCESS (LF): Patched /wards/locate with nearest-ward fallback.")
    else:
        print("ERROR: Could not find target text. Printing context around line 675:")
        lines = content.splitlines()
        for i, line in enumerate(lines[670:685], start=671):
            print(f"  {i}: {repr(line)}")
