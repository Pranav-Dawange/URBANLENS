import requests, json, sys

# Test 1: GET /wards
print("=" * 60)
print("TEST 1: GET /wards")
try:
    r1 = requests.get("http://localhost:8000/wards", timeout=15)
    print(f"Status: {r1.status_code}")
    data = r1.json()
    print(f"Type: {type(data)}, Length: {len(data) if isinstance(data, list) else 'N/A'}")
    if isinstance(data, list) and len(data) > 0:
        print("First item:", json.dumps(data[0], indent=2))
    else:
        print("Full response:", json.dumps(data, indent=2)[:500])
except Exception as e:
    print(f"ERROR: {e}")

# Test 2: GET /wards/geojson
print("\n" + "=" * 60)
print("TEST 2: GET /wards/geojson")
try:
    r2 = requests.get("http://localhost:8000/wards/geojson", timeout=15)
    print(f"Status: {r2.status_code}")
    data2 = r2.json()
    feats = data2.get("features", [])
    print(f"Features count: {len(feats)}")
    if feats:
        f0 = feats[0]
        print("First feature properties:", json.dumps(f0.get("properties", {}), indent=2))
        geom = f0.get("geometry", {})
        print(f"First feature geometry type: {geom.get('type')}")
        coords = geom.get("coordinates", [])
        print(f"Coordinates depth check: len(coords)={len(coords)}")
except Exception as e:
    print(f"ERROR: {e}")
