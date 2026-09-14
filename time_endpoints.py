import requests, time

print("Timing /wards/geojson...")
t0 = time.time()
r = requests.get("http://localhost:8000/wards/geojson", timeout=60)
elapsed = time.time() - t0
print(f"Status: {r.status_code}, Time: {elapsed:.2f}s, Features: {len(r.json().get('features', []))}")

print("\nTiming /wards...")
t0 = time.time()
r2 = requests.get("http://localhost:8000/wards", timeout=60)
elapsed2 = time.time() - t0
print(f"Status: {r2.status_code}, Time: {elapsed2:.2f}s, Count: {len(r2.json())}")
