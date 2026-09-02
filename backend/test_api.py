import requests
import time
import json

BASE_URL = "http://127.0.0.1:8000"

def test_endpoint(name, method, url, **kwargs):
    print(f"\n--- Testing {name} ---")
    start = time.time()
    try:
        if method == "GET":
            response = requests.get(url, **kwargs)
        elif method == "POST":
            response = requests.post(url, **kwargs)
        
        elapsed = time.time() - start
        print(f"[{response.status_code}] Response time: {elapsed:.3f}s")
        
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, list):
                print(f"Returned list of {len(data)} items. First item: {json.dumps(data[0], indent=2)}")
            else:
                print(json.dumps(data, indent=2))
            return data
        else:
            print("Error:", response.text)
            return None
    except Exception as e:
        print("Exception:", e)
        return None

def main():
    # 1. Test /nearest
    loc = test_endpoint("GET /nearest", "GET", f"{BASE_URL}/nearest", params={"lon": 73.8567, "lat": 18.5204})
    
    if not loc:
        print("Cannot continue without location_id")
        return
        
    location_id = loc["location_id"]
    
    # 2. Test /predict
    test_endpoint(f"GET /predict/{location_id}", "GET", f"{BASE_URL}/predict/{location_id}")
    
    # 3. Test /explain
    test_endpoint(f"GET /explain/{location_id}", "GET", f"{BASE_URL}/explain/{location_id}")
    
    # 4. Test /simulate
    changes = {"NDVI": 0.5, "NDBI": -0.2}
    payload = {"location_id": location_id, "changes": changes}
    test_endpoint("POST /simulate", "POST", f"{BASE_URL}/simulate", json=payload)
    
    # 5. Test /hotspots (Initial)
    test_endpoint("GET /hotspots (Initial Call)", "GET", f"{BASE_URL}/hotspots")
    
    # 6. Test /hotspots (Cached)
    test_endpoint("GET /hotspots (Cached Call)", "GET", f"{BASE_URL}/hotspots")

if __name__ == "__main__":
    main()
