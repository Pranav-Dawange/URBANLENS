from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import sys
import os
import time
import httpx
import json
from cachetools import TTLCache

# Ensure the root of the project is in the Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database.db_utils as dbu
import models.simulation_module as sim

# Cache for hotspots: max 1 item, TTL 300 seconds (5 minutes)
# Note: Using an in-memory cache to avoid redundant Supabase queries for the top 100 hotspots,
# since they don't change between frequent concurrent requests.
hotspots_cache = TTLCache(maxsize=1, ttl=300)

app = FastAPI(title="UrbanLensAI Backend")

# Allow CORS for easy frontend integration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class SimulationRequest(BaseModel):
    location_id: int
    changes: dict

class ChatRequest(BaseModel):
    message: str
    lon: float
    lat: float

# Ollama config
OLLAMA_URL    = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL  = "llama3.2:3b"
OLLAMA_TIMEOUT = 60  # seconds — generous for cold Ollama start; fallback still fires if exceeded

@app.on_event("startup")
async def startup_event():
    print("Starting up: Preloading model and explainer...")
    # Trigger lazy loading of the RF model so the first request is fast
    dbu._get_model()
    print("Model preloaded successfully.")

    # Warm up Ollama: fire a minimal dummy prompt so llama3.2:3b is loaded
    # into RAM before any real user request arrives. Without this, the first
    # /chat call pays a ~18-25s cold-load penalty that blows the timeout.
    print("Starting up: Warming up Ollama (loading llama3.2:3b into memory)...")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            await client.post(
                OLLAMA_URL,
                json={"model": OLLAMA_MODEL, "prompt": "hi", "stream": False},
            )
        print("Ollama warmup complete.")
    except Exception as exc:
        print(f"[WARN] Ollama warmup failed (service may not be running): {exc}")

@app.get("/")
async def root():
    return RedirectResponse(url="/docs")

@app.get("/nearest")
async def get_nearest(lon: float = Query(...), lat: float = Query(...)):
    t0 = time.time()
    loc = dbu.get_nearest_location(lon, lat)
    t_db = time.time() - t0
    print(f"[TIMING] /nearest DB call: {t_db:.3f}s")
    if loc is None:
        raise HTTPException(status_code=404, detail="No nearest location found.")
    
    t_total = time.time() - t0
    print(f"[TIMING] /nearest Total endpoint time: {t_total:.3f}s")
    return loc

@app.get("/predict/{location_id}")
async def predict_location(location_id: int):
    t0 = time.time()
    try:
        prediction = dbu.get_prediction(location_id)
        t_db = time.time() - t0
        print(f"[TIMING] /predict DB call: {t_db:.3f}s")
        t_total = time.time() - t0
        print(f"[TIMING] /predict Total endpoint time: {t_total:.3f}s")
        return prediction
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.get("/explain/{location_id}")
async def explain_location(location_id: int):
    try:
        explanation = dbu.get_explanation(location_id)
        return explanation
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.post("/simulate")
async def simulate(req: SimulationRequest):
    # 1. Fetch the raw location to build the base feature row
    loc_resp = (
        dbu._supabase.table("locations")
        .select("id, longitude, latitude, ndvi, ndbi, ndwi, elevation, slope, population, landcover, actual_lst")
        .eq("id", req.location_id)
        .limit(1)
        .execute()
    )
    if not loc_resp.data:
        raise HTTPException(status_code=404, detail=f"Location {req.location_id} not found.")
    
    loc = dbu._row_to_loc_dict(loc_resp.data[0])
    
    # 2. Reconstruct features
    base_feature_row = dbu._build_feature_row(loc)
    
    # 3. Get the model and explainer
    model, _ = dbu._get_model()
    explainer = dbu._get_explainer()
    
    # 4. Simulate the scenario
    try:
        result = sim.simulate_scenario(base_feature_row, req.changes, model, explainer)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    # 5. Log it to the database
    dbu.log_simulation(req.location_id, req.changes, result)
    
    return result

@app.get("/hotspots")
async def get_hotspots():
    t0 = time.time()
    if "hotspots" in hotspots_cache:
        t_cache = time.time() - t0
        print(f"[TIMING] /hotspots CACHE HIT. Time: {t_cache:.5f}s")
        return hotspots_cache["hotspots"]
    
    print(f"[TIMING] /hotspots CACHE MISS. Querying DB...")
    t_start_db = time.time()
    hotspots = dbu.get_hotspots(100)
    t_db = time.time() - t_start_db
    print(f"[TIMING] /hotspots DB call: {t_db:.3f}s")
    
    hotspots_cache["hotspots"] = hotspots
    t_total = time.time() - t0
    print(f"[TIMING] /hotspots Total endpoint time: {t_total:.3f}s")
    return hotspots


@app.post("/chat")
async def chat(req: ChatRequest):
    """
    Accepts a natural-language question plus map coordinates.
    1. Looks up the nearest pixel to (lon, lat).
    2. Fetches the RF prediction + SHAP explanation for that pixel.
    3a. If the message implies a hypothetical change, runs simulate_scenario()
        with a mapped change vector and injects the real numbers into the prompt.
    3b. Otherwise uses SHAP-only grounding.
    4. Calls Ollama llama3.2:3b and returns the grounded response.

    /api/generate is used (not /api/chat) because this is a single-turn
    grounded-QA call — no conversation state needed.
    """
    t0 = time.time()

    # ------------------------------------------------------------------ #
    # Keyword → feature-change mapping
    # Each entry: (keywords, change_dict, human_description)
    # NDVI = vegetation index (0=bare, 1=dense green)
    # NDBI = built-up index (positive = more urban surface)
    # ------------------------------------------------------------------ #
    HYPOTHETICAL_SCENARIOS = [
        (
            ["tree", "trees", "vegetation", "green", "plant", "plants", "forest", "park"],
            {"NDVI": 0.3, "NDVI_nbhd16_mean": 0.15, "NDWI": 0.05},
            "adding more vegetation/trees (NDVI +0.3)",
        ),
        (
            ["building", "buildings", "concrete", "urban", "develop", "construction"],
            {"NDBI": 0.2, "NDBI_nbhd16_mean": 0.1},
            "increasing built-up surface (NDBI +0.2)",
        ),
        (
            ["water", "lake", "pond", "wetland", "irrigat"],
            {"NDWI": 0.2, "NDWI_nbhd16_mean": 0.1},
            "adding water bodies (NDWI +0.2)",
        ),
        (
            ["remove building", "demolish", "less concrete", "fewer building", "reduce urban"],
            {"NDBI": -0.2, "NDBI_nbhd16_mean": -0.1},
            "reducing built-up surface (NDBI -0.2)",
        ),
    ]

    # Detect hypothetical intent: must contain a trigger phrase AND an
    # implication of change ("what if", "add", "more", "increase", "reduce", etc.)
    CHANGE_TRIGGERS = ["what if", "add", "more", "increase", "reduce", "remove",
                       "plant", "build", "install", "grow", "replace", "would happen"]

    msg_lower = req.message.lower()
    is_hypothetical = any(t in msg_lower for t in CHANGE_TRIGGERS)

    matched_scenario = None
    if is_hypothetical:
        for keywords, changes, description in HYPOTHETICAL_SCENARIOS:
            if any(kw in msg_lower for kw in keywords):
                matched_scenario = (changes, description)
                break

    # ------------------------------------------------------------------ #
    # 1. Spatial lookup
    # ------------------------------------------------------------------ #
    loc = dbu.get_nearest_location(req.lon, req.lat)
    if loc is None:
        raise HTTPException(status_code=404, detail="No location found near the given coordinates.")
    location_id = loc["location_id"]

    # ------------------------------------------------------------------ #
    # 2. Fetch prediction + SHAP explanation
    # ------------------------------------------------------------------ #
    try:
        prediction  = dbu.get_prediction(location_id)
        explanation = dbu.get_explanation(location_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    predicted_lst = prediction.get("predicted_lst")
    base_value    = explanation.get("base_value")
    contributors  = explanation.get("top_contributors", [])

    # ------------------------------------------------------------------ #
    # 3a. Simulation path (hypothetical questions only)
    # ------------------------------------------------------------------ #
    sim_result = None
    if matched_scenario is not None:
        changes, scenario_description = matched_scenario
        try:
            # Build feature row using the existing loc dict already fetched
            # Need the full raw location row to build features
            loc_resp = (
                dbu._supabase.table("locations")
                .select("id, longitude, latitude, ndvi, ndbi, ndwi, elevation, slope, population, landcover, actual_lst")
                .eq("id", location_id)
                .limit(1)
                .execute()
            )
            if loc_resp.data:
                raw_loc = dbu._row_to_loc_dict(loc_resp.data[0])
                base_feature_row = dbu._build_feature_row(raw_loc)
                model, _ = dbu._get_model()
                sim_result = sim.simulate_scenario(base_feature_row, changes, model)
                sim_result["scenario_description"] = scenario_description
                print(f"[CHAT] Simulation: {scenario_description} -> delta {sim_result['change_C']:+.2f}C")
        except Exception as exc:
            print(f"[CHAT] Simulation failed (falling back to SHAP-only): {exc}")
            sim_result = None

    # ------------------------------------------------------------------ #
    # 3b. Build grounding payload
    # ------------------------------------------------------------------ #
    grounded_data = {
        "location_id":      location_id,
        "coordinates":      {"lon": req.lon, "lat": req.lat},
        "predicted_lst_c":  round(predicted_lst, 2),
        "shap_base_value":  round(base_value, 2),
        "top_contributors": contributors,
    }
    if sim_result:
        grounded_data["simulation"] = {
            "scenario":        sim_result["scenario_description"],
            "baseline_lst_c":  sim_result["baseline_LST_C"],
            "simulated_lst_c": sim_result["simulated_LST_C"],
            "change_c":        sim_result["change_C"],
        }

    # ------------------------------------------------------------------ #
    # 4. Build strict grounding prompt
    # ------------------------------------------------------------------ #
    contributors_text = "\n".join(
        f"  - {c['feature']}: {'+' if c['contribution'] > 0 else ''}{c['contribution']:.4f}°C"
        for c in contributors[:5]
    )

    if sim_result:
        # Simulation-grounded prompt
        prompt = f"""You are UrbanLensAI, an AI assistant for an urban heat island analysis tool for Pune, India.

You have been given the following VERIFIED MODEL OUTPUT for a specific location. You MUST answer the user's question using ONLY this data. Do NOT invent additional facts, numbers, or claims not present in this data.

--- VERIFIED MODEL DATA ---
Location: ({req.lon:.6f}, {req.lat:.6f})
Current Predicted Land Surface Temperature: {predicted_lst:.2f}°C
City average (SHAP base): {base_value:.2f}°C

Simulation result for scenario '{sim_result['scenario_description']}':
  Baseline LST:   {sim_result['baseline_LST_C']:.2f}°C
  Simulated LST:  {sim_result['simulated_LST_C']:.2f}°C
  Temperature change: {sim_result['change_C']:+.2f}°C

Top current SHAP contributors:
{contributors_text}
--- END OF MODEL DATA ---

User question: {req.message}

Answer concisely (2-4 sentences) using the simulation numbers above. State the exact predicted temperature change in degrees Celsius. Do not add information not present in the data above."""
    else:
        # SHAP-only prompt (non-hypothetical)
        prompt = f"""You are UrbanLensAI, an AI assistant for an urban heat island analysis tool for Pune, India.

You have been given the following VERIFIED MODEL OUTPUT for a specific location. You MUST answer the user's question using ONLY this data. Do NOT invent additional facts, numbers, or claims not present in this data. If you cannot answer from the data alone, say so.

--- VERIFIED MODEL DATA ---
Location: ({req.lon:.6f}, {req.lat:.6f})
Predicted Land Surface Temperature: {predicted_lst:.2f}°C
SHAP base value (city average): {base_value:.2f}°C

Top factors pushing LST above/below average:
{contributors_text}
(Positive = pushes temperature UP, Negative = pushes temperature DOWN)
--- END OF MODEL DATA ---

User question: {req.message}

Answer concisely (2-4 sentences) using ONLY the data above. Do not add information not present in the data above."""

    # ------------------------------------------------------------------ #
    # 5. Call Ollama with timeout + graceful fallback
    # ------------------------------------------------------------------ #
    t_llm_start = time.time()
    ollama_response_text = None
    fallback_triggered   = False

    try:
        async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
            resp = await client.post(
                OLLAMA_URL,
                json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
            )
            resp.raise_for_status()
            ollama_response_text = resp.json().get("response", "").strip()
    except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as exc:
        fallback_triggered = True
        print(f"[CHAT] Ollama unavailable: {exc}")
    except Exception as exc:
        fallback_triggered = True
        print(f"[CHAT] Unexpected Ollama error: {exc}")

    t_llm = time.time() - t_llm_start
    t_total = time.time() - t0
    print(f"[TIMING] /chat  LLM call: {t_llm:.3f}s | Total: {t_total:.3f}s | "
          f"hypothetical={matched_scenario is not None} | fallback={fallback_triggered}")

    if fallback_triggered or not ollama_response_text:
        if sim_result:
            response_text = (
                f"Natural language unavailable. Simulation: {sim_result['scenario_description']} "
                f"→ {sim_result['baseline_LST_C']:.2f}°C → {sim_result['simulated_LST_C']:.2f}°C "
                f"(Δ{sim_result['change_C']:+.2f}°C)."
            )
        else:
            response_text = (
                "Natural language explanation unavailable — Ollama service not responding. "
                f"Structured data: Predicted LST = {predicted_lst:.2f}°C (city avg {base_value:.2f}°C)."
            )
    else:
        response_text = ollama_response_text

    return {
        "response":      response_text,
        "grounded_data": grounded_data,
        "location":      {"lon": req.lon, "lat": req.lat},
    }
