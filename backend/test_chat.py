"""
Runs only the 4 /chat test cases to re-verify Ollama integration
after the startup warmup fix.
"""
import requests
import time
import json

BASE_URL = "http://127.0.0.1:8000"

def test_chat(name, message, lon, lat):
    print(f"\n--- {name} ---")
    start = time.time()
    try:
        resp = requests.post(
            f"{BASE_URL}/chat",
            json={"message": message, "lon": lon, "lat": lat},
            timeout=90,
        )
        elapsed = time.time() - start
        print(f"[{resp.status_code}] Response time: {elapsed:.3f}s")
        data = resp.json()
        # Print only the response text + LST, not the full grounded_data blob
        print(f"  predicted_lst_c : {data['grounded_data']['predicted_lst_c']}°C")
        print(f"  shap_base_value : {data['grounded_data']['shap_base_value']}°C")
        print(f"  LLM response:\n    {data['response']}")
    except Exception as e:
        print("Exception:", e)

HOT_LON, HOT_LAT   = 73.9057908132034, 18.4136217781177
COOL_LON, COOL_LAT = 73.7900, 18.5500

test_chat("[A] Why is this area hot?",                   "Why is this area so hot?",                   HOT_LON, HOT_LAT)
test_chat("[B] What if we added more trees?",            "What would happen if we added more trees here?", HOT_LON, HOT_LAT)
test_chat("[C] What's the temperature here and why?",    "What's the temperature here and why?",       COOL_LON, COOL_LAT)
test_chat("[D] Off-topic edge case",                     "What's the capital of France?",              HOT_LON, HOT_LAT)
