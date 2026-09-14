import requests, time
t0 = time.time()
r = requests.get('http://localhost:8000/wards/geojson')
data = r.json()
print(f"Time: {time.time()-t0:.2f}s")
print(f"Type: {data.get('type')}")
print(f"Features: {len(data.get('features', []))}")
