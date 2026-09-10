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

# Cache for ward summaries: max 1 item, TTL 3600 seconds (1 hour).
# Ward summaries are recomputed only when build_ward_summary.py is re-run
# (not on every request), so a long TTL is appropriate.
wards_cache = TTLCache(maxsize=1, ttl=3600)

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
# /api/generate is used only for the startup warmup (simple text ping).
# The /chat agentic endpoint uses /api/chat (supports the "tools" parameter).
OLLAMA_GENERATE_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_CHAT_URL     = "http://127.0.0.1:11434/api/chat"
OLLAMA_MODEL        = "llama3.2:3b"
OLLAMA_TIMEOUT      = 90  # seconds — generous; each agent iteration can take ~15-20s

# -----------------------------------------------------------------------
# TOOL DEFINITIONS — four callable tools exposed to the LLM.
# Schemas follow the OpenAI / Ollama function-calling format exactly.
# location_id is always pre-resolved from coordinates before the agent loop,
# so the model only needs to choose WHICH tools to call and with what args.
# -----------------------------------------------------------------------
URBANLENS_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_prediction",
            "description": (
                "Get the Random Forest model's predicted Land Surface Temperature (LST) "
                "in degrees Celsius for a specific location in Pune. "
                "Call this whenever the user asks about current temperature, heat level, "
                "or wants a baseline LST at this location."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location_id": {
                        "type": "integer",
                        "description": "The unique location identifier (already known from context).",
                    }
                },
                "required": ["location_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_explanation",
            "description": (
                "Get the SHAP-based explanation of WHY a location has its predicted LST. "
                "Returns the top contributing features (e.g. NDVI, NDBI, elevation) and "
                "their positive/negative contributions in degrees Celsius. "
                "Call this when the user asks WHY an area is hot/cool, or what factors "
                "drive the temperature, or to explain the heat at a location."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location_id": {
                        "type": "integer",
                        "description": "The unique location identifier (already known from context).",
                    }
                },
                "required": ["location_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "simulate_scenario",
            "description": (
                "Run a what-if simulation: apply feature changes to this location and see "
                "the predicted LST change. Use this when the user asks hypothetical questions "
                "like 'what if we add trees', 'what if there's more concrete', 'what would "
                "happen if we add water bodies', etc. "
                "Returns baseline_LST_C, simulated_LST_C, and change_C (delta in Celsius)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location_id": {
                        "type": "integer",
                        "description": "The unique location identifier (already known from context).",
                    },
                    "changes": {
                        "type": "object",
                        "description": (
                            "Feature changes to simulate as delta values applied to the baseline. "
                            "Supported keys: "
                            "'NDVI' (vegetation index, range 0-1; increase = more trees/greenery), "
                            "'NDBI' (built-up index, range -1 to 1; increase = more buildings/concrete), "
                            "'NDWI' (water index, range -1 to 1; increase = more water bodies), "
                            "'NDVI_nbhd16_mean' (neighbourhood vegetation mean), "
                            "'NDBI_nbhd16_mean' (neighbourhood built-up mean), "
                            "'NDWI_nbhd16_mean' (neighbourhood water mean). "
                            "Example for adding trees: {'NDVI': 0.3, 'NDVI_nbhd16_mean': 0.15}"
                        ),
                        "additionalProperties": {"type": "number"},
                    },
                },
                "required": ["location_id", "changes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_hotspots",
            "description": (
                "Get the top-N hottest locations in Pune, ranked by predicted LST descending. "
                "Call this when the user asks to compare the current location against the "
                "hottest parts of the city, or wants to know where the urban heat islands are, "
                "or asks questions like 'how does this compare to the hottest place in Pune'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "n": {
                        "type": "integer",
                        "description": "Number of hotspot locations to return. Default 5, max 20.",
                    }
                },
                "required": [],
            },
        },
    },
]

# -----------------------------------------------------------------------
# SYSTEM PROMPT TEMPLATE — injected before every agent conversation.
# Rules are strict to enforce grounding (no hallucinated numbers) and
# minimum-tool usage (don't call explanation if only temperature was asked).
# -----------------------------------------------------------------------
AGENT_SYSTEM_PROMPT_TEMPLATE = """\
You are UrbanLensAI, an AI assistant for urban heat island analysis in Pune, India.
You have access to tools that return VERIFIED real model data from a Random Forest model \
trained on Pune satellite imagery.

STRICT RULES you must follow every time:

1. TOOL REQUIREMENT: For ANY question about temperature, heat, land surface, vegetation, \
urban development, water bodies, or anything specific to THIS location — you MUST call \
at least one tool before answering. NEVER answer location-specific questions from memory \
or general knowledge. NEVER invent numbers, temperatures, or SHAP values.

2. MINIMUM TOOLS: Use the MINIMUM set of tools needed to answer the specific question:
   - "What is the temperature here?" → call get_prediction ONLY
   - "Why is this area hot / what causes the heat?" → call get_prediction AND get_explanation
   - "What if we add trees / more concrete / water?" → call simulate_scenario
   - "How does this compare to the hottest place?" → call get_prediction AND get_hotspots
   Do NOT call get_explanation if the user only asked for the temperature.
   Do NOT call simulate_scenario unless the user asked a hypothetical question.

3. GROUNDING: After tool calls, answer using ONLY numbers and facts from tool results. \
If a tool result contains the temperature, quote it exactly. Do not add extra facts.

4. OFF-TOPIC: If the question is NOT about urban heat, land surface temperature, Pune \
geography, vegetation, buildings, or this location — politely decline and call NO tools.

5. RESPONSE: Answer concisely (2-5 sentences). Quote key numbers from tool results.

Current location context:
  location_id : {location_id}
  coordinates : lon={lon:.6f}, lat={lat:.6f} (Pune, India)
  
Use location_id={location_id} when calling any tool that requires a location_id.\
"""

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
                OLLAMA_GENERATE_URL,
                json={"model": OLLAMA_MODEL, "prompt": "hi", "stream": False},
            )
        print("Ollama warmup complete.")
    except Exception as exc:
        print(f"[WARN] Ollama warmup failed (service may not be running): {exc}")

_startup_time = __import__('time').time()

@app.get("/health")
async def health():
    """
    Lightweight connectivity check for the frontend.
    Returns HTTP 200 with JSON payload confirming the backend is up.
    """
    return {
        "status": "ok",
        "model":  "urbanlens_rf_v1",
        "uptime_s": round(__import__('time').time() - _startup_time, 1),
    }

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


# -----------------------------------------------------------------------
# PLANNER VIEW ENDPOINTS
# These endpoints expose the ward-level heat-vulnerability summaries for
# government and planning users.  They are read-only and additive — they
# do not affect any existing endpoint behaviour.
#
# Data source: ward_summary Supabase table, populated by running:
#   python database/build_ward_summary.py
#
# Priority score methodology: docs/ward_methodology.md
# -----------------------------------------------------------------------

@app.get("/wards")
async def get_wards():
    """
    Return all PMC administrative wards sorted by environmental
    heat-vulnerability priority score (descending).

    Each ward entry includes:
    - ward_id, ward_name — PMC administrative ward identifier and name
    - mean_predicted_lst — mean RF-predicted Land Surface Temperature (°C)
    - max_predicted_lst  — highest predicted LST pixel in the ward (°C)
    - mean_ndvi          — mean vegetation index (higher = greener)
    - mean_ndbi          — mean built-up index (higher = more built-up)
    - mean_population    — mean WorldPop population density
    - pixel_count        — number of 30m pixels in this ward (transparency)
    - priority_score     — environmental heat-vulnerability score ∈ [0,1]
    - low_confidence     — TRUE if pixel_count < 50 (interpret with caution)
    - computed_at        — timestamp of last summary computation

    Priority score formula:
        0.40 × norm(mean_predicted_lst)
      + 0.35 × norm(1 − mean_ndvi)       [vegetation deficit]
      + 0.25 × norm(mean_population)

    This score reflects ONLY heat, vegetation, and population exposure.
    It does NOT incorporate roads, infrastructure, or development data.

    Results are cached for 1 hour (TTL) to avoid redundant Supabase queries.
    Call GET /wards to force a refresh after running build_ward_summary.py.
    """
    t0 = time.time()
    if "wards" in wards_cache:
        print(f"[TIMING] /wards CACHE HIT. Time: {time.time()-t0:.5f}s")
        return wards_cache["wards"]

    print("[TIMING] /wards CACHE MISS. Querying Supabase...")
    t_db = time.time()
    wards = dbu.get_all_wards()
    print(f"[TIMING] /wards DB call: {time.time()-t_db:.3f}s | {len(wards)} wards")

    if not wards:
        # Table not yet populated — return a clear, actionable error
        raise HTTPException(
            status_code=503,
            detail=(
                "Ward summary data not yet available. "
                "Run: python database/build_ward_summary.py"
            ),
        )

    wards_cache["wards"] = wards
    print(f"[TIMING] /wards Total: {time.time()-t0:.3f}s")
    return wards

# -----------------------------------------------------------------------
# LIVE TEMPERATURE ENDPOINT
#
# Registered BEFORE /wards/{ward_id} so that FastAPI does not match the
# literal segment "live-temperature" against the {ward_id} path parameter.
#
# Data source distinction (never conflate these two fields):
#   live_air_temperature_c  → Open-Meteo free API (real-time 2m air temp)
#   mean_predicted_lst_c    → UrbanLensAI RF model (static Land Surface Temp)
#
# LST = how hot the ground surface is (satellite-derived, our model).
# Air temp = ambient shade temperature (weather API, NOT our model).
# LST typically runs 5-15°C HIGHER than air temperature over built-up
# surfaces.  The two will always differ and must not be merged.
# -----------------------------------------------------------------------

# In-memory cache for the full endpoint response (60 s TTL).
# Separate from the per-ward TTL cache inside db_utils._LIVE_TEMP_CACHE.
_live_temp_endpoint_cache: dict = {}   # {"data": [...], "expires_at": datetime}


@app.get("/wards/live-temperature")
async def get_wards_live_temperature():
    """
    Return all 15 PMC administrative wards with BOTH:
      - live_air_temperature_c  : Real-time 2m air temperature from Open-Meteo
                                  (live, from a public weather API, NOT our model)
      - mean_predicted_lst_c    : Mean Land Surface Temperature from our RF model
                                  (static prediction, aggregated at ward level)

    These two fields are DISTINCT physical quantities and must be displayed
    separately, not merged or averaged together.

    Caching behaviour
    -----------------
    Live temperatures are cached per-ward for 10 minutes (configurable via
    db_utils.LIVE_TEMP_CACHE_TTL_SECONDS).  The endpoint itself caches the
    full response for 60 seconds to avoid redundant Supabase queries on
    rapid consecutive loads.

    live_temp_from_cache=True in a ward entry means that ward\'s temperature
    was served from the 10-minute cache (no Open-Meteo API call was made).

    Performance note
    ----------------
    First call: fetches ward summaries from Supabase + calls Open-Meteo for
    each ward (15 sequential HTTP calls, each 5 s timeout).  Expect 2-5 s.
    Subsequent calls within 10 minutes: all temperatures are cached.
    Expect <100 ms (only a Supabase read or endpoint cache hit).
    """
    import datetime as _dt

    t0 = time.time()

    # --- Endpoint-level cache (60 s) ---
    now = _dt.datetime.utcnow()
    cached = _live_temp_endpoint_cache.get("data")
    exp    = _live_temp_endpoint_cache.get("expires_at")
    if cached and exp and now < exp:
        print(f"[TIMING] /wards/live-temperature ENDPOINT CACHE HIT. {time.time()-t0:.4f}s")
        return cached

    print("[TIMING] /wards/live-temperature CACHE MISS. Fetching...")
    t_fetch = time.time()

    try:
        result = dbu.get_all_wards_with_live_temp()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Failed to build live temperature response: {exc}. "
                "Ensure ward_summary is populated "
                "(run: python database/build_ward_summary.py)."
            ),
        )

    if not result:
        raise HTTPException(
            status_code=503,
            detail=(
                "Ward summary data not yet available. "
                "Run: python database/build_ward_summary.py"
            ),
        )

    t_fetch_done = time.time() - t_fetch
    live_count   = sum(1 for w in result if w["live_air_temperature_c"] is not None)
    cached_count = sum(1 for w in result if w["live_temp_from_cache"])
    print(
        f"[TIMING] /wards/live-temperature: fetched {len(result)} wards "
        f"({live_count} with live temps, {cached_count} from cache) "
        f"in {t_fetch_done:.3f}s"
    )

    # Wrap in a structured response envelope with a clear disambiguation note
    response = {
        "wards": result,
        "ward_count": len(result),
        "data_sources": {
            "live_air_temperature_c": {
                "description": (
                    "Real-time 2m air temperature (degC) from the Open-Meteo "
                    "free weather API, queried at each ward's geographic centroid. "
                    "This is NOT an output of the UrbanLensAI model."
                ),
                "api":         "https://open-meteo.com/",
                "field":       "current.temperature_2m",
                "cache_ttl_s": dbu.LIVE_TEMP_CACHE_TTL_SECONDS,
            },
            "mean_predicted_lst_c": {
                "description": (
                    "Mean Land Surface Temperature (degC) predicted by the "
                    "UrbanLensAI Random Forest model, aggregated from 30m "
                    "satellite imagery pixels within each ward. "
                    "This is a STATIC model prediction, not a live reading."
                ),
                "model":  "UrbanLensAI RF v1 (urbanlens_rf_deploy_model.pkl)",
                "source": "Landsat-8 LST, NDVI, NDBI, NDWI, population, elevation",
            },
        },
        "note": (
            "LST (Land Surface Temperature) and air temperature are "
            "fundamentally different quantities. LST measures how hot the "
            "ground surface is; air temperature measures ambient shade "
            "temperature at 2m. Over built-up surfaces at midday, LST "
            "typically runs 5-15 degC higher than air temperature. "
            "Do not merge or average the two fields."
        ),
        "generated_at_utc": now.isoformat(timespec="seconds"),
        "total_latency_s":  round(time.time() - t0, 3),
    }

    # Cache the full response for 60 seconds
    _live_temp_endpoint_cache["data"]       = response
    _live_temp_endpoint_cache["expires_at"] = now + _dt.timedelta(seconds=60)

    return response


@app.post("/wards/live-temperature/cache/invalidate")
async def invalidate_live_temp_cache():
    """
    Invalidate BOTH the 10-minute per-ward live temperature cache
    (inside db_utils) AND the 60-second endpoint response cache.

    Use this to force a fresh Open-Meteo API call on the next request
    without waiting for the TTL to expire.
    """
    dbu._LIVE_TEMP_CACHE.clear()
    _live_temp_endpoint_cache.clear()
    return {
        "message": (
            "Live temperature caches invalidated. "
            "Next GET /wards/live-temperature will re-fetch from Open-Meteo."
        )
    }

@app.get("/wards/{ward_id}")
async def get_ward(ward_id: str):
    """
    Return the heat-vulnerability summary for a single PMC administrative ward.

    Parameters
    ----------
    ward_id : str
        Slug identifier for the ward, e.g. 'admin-ward-01-aundh'.
        Obtain valid ward_ids from GET /wards.

    Returns the same fields as each entry in GET /wards.

    Raises 404 if the ward_id is not found in the ward_summary table.
    Raises 503 if the ward_summary table has not been populated yet.

    NOTE: This route is registered AFTER /wards/live-temperature so the
    literal segment 'live-temperature' is never matched as a ward_id.
    """
    try:
        ward = dbu.get_ward_by_id(ward_id)
        return ward
    except ValueError as e:
        msg = str(e)
        if "not found" in msg:
            raise HTTPException(status_code=404, detail=msg)
        raise HTTPException(status_code=503, detail=msg)


@app.post("/wards/cache/invalidate")
async def invalidate_wards_cache():
    """
    Invalidate the in-memory ward summary cache.

    Call this after running build_ward_summary.py so the next GET /wards
    request fetches fresh data from Supabase without waiting for the
    1-hour TTL to expire.
    """
    wards_cache.clear()
    return {"message": "Ward summary cache invalidated. Next GET /wards will fetch fresh data."}


@app.post("/chat")
async def chat(req: ChatRequest):
    """
    Genuine tool-calling agent endpoint.

    Architecture (agentic, not scripted):
    1. Resolve coordinates → location_id via PostGIS KNN (only pre-step).
       NO prediction/explanation data is pre-fetched before the LLM runs.
    2. Build a conversation with a grounding system prompt + user message.
    3. POST to Ollama /api/chat with URBANLENS_TOOLS definitions.
    4. Agent loop (max MAX_AGENT_ITERATIONS = 4):
       a. If the LLM response contains tool_calls:
          - Execute each tool call against the real backend functions.
          - Append assistant message + tool result messages to conversation.
          - POST again to Ollama (next iteration).
       b. If the LLM response has a text content and no tool_calls: done.
    5. Return: final response text + tool_call_trace (full trace of every
       tool called, with arguments and results) + agent_iterations count.

    The LLM decides which tools to call — not keyword matching in Python.
    """
    MAX_AGENT_ITERATIONS = 4
    t0 = time.time()

    # ------------------------------------------------------------------ #
    # Step 1: Spatial lookup — the ONLY pre-step before the agent loop.
    # location_id is injected into the system prompt as context so the LLM
    # can pass it to tools. NO prediction or explanation data is fetched here.
    # ------------------------------------------------------------------ #
    loc = dbu.get_nearest_location(req.lon, req.lat)
    if loc is None:
        raise HTTPException(status_code=404, detail="No location found near the given coordinates.")
    location_id = loc["location_id"]
    print(f"[AGENT] Resolved location_id={location_id} from ({req.lon:.6f}, {req.lat:.6f})")

    # ------------------------------------------------------------------ #
    # Step 2: Build initial conversation messages
    # ------------------------------------------------------------------ #
    system_prompt = AGENT_SYSTEM_PROMPT_TEMPLATE.format(
        location_id=location_id,
        lon=req.lon,
        lat=req.lat,
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user",   "content": req.message},
    ]

    # ------------------------------------------------------------------ #
    # Step 3: Tool executor — dispatches LLM tool_calls to real functions.
    # This is the ONLY place where prediction/explanation/simulation data
    # is fetched — triggered by the LLM's own decision, not backend logic.
    # ------------------------------------------------------------------ #
    def execute_tool(tool_name: str, tool_args: dict) -> dict:
        """
        Dispatch a tool call to the appropriate backend function.
        Returns a dict result that will be serialised to JSON and sent
        back to the LLM as a 'tool' role message.
        """
        if tool_name == "get_prediction":
            loc_id = int(tool_args["location_id"])
            return dbu.get_prediction(loc_id)

        elif tool_name == "get_explanation":
            loc_id = int(tool_args["location_id"])
            return dbu.get_explanation(loc_id)

        elif tool_name == "simulate_scenario":
            loc_id  = int(tool_args["location_id"])
            changes = tool_args.get("changes", {})
            # Ensure all change values are floats
            changes = {k: float(v) for k, v in changes.items()}

            # Fetch the full raw location row to build feature vector
            loc_resp = (
                dbu._supabase.table("locations")
                .select(
                    "id, longitude, latitude, ndvi, ndbi, ndwi, "
                    "elevation, slope, population, landcover, actual_lst"
                )
                .eq("id", loc_id)
                .limit(1)
                .execute()
            )
            if not loc_resp.data:
                return {"error": f"location_id={loc_id} not found"}

            raw_loc          = dbu._row_to_loc_dict(loc_resp.data[0])
            base_feature_row = dbu._build_feature_row(raw_loc)
            model, _         = dbu._get_model()
            result           = sim.simulate_scenario(base_feature_row, changes, model)

            # Persist simulation to the database
            dbu.log_simulation(loc_id, changes, result)
            return result

        elif tool_name == "get_hotspots":
            n = int(tool_args.get("n", 5))
            n = max(1, min(n, 20))  # clamp to [1, 20]
            return {"hotspots": dbu.get_hotspots(n)}

        else:
            return {"error": f"Unknown tool: {tool_name}"}

    # ------------------------------------------------------------------ #
    # Step 4: Agent loop — POST /api/chat → check tool_calls → execute →
    # feed results back → repeat until final text or max iterations reached.
    # ------------------------------------------------------------------ #
    tool_call_trace: list[dict] = []   # full record of every tool invocation
    final_response_text: str    = ""
    fallback_triggered: bool    = False
    iterations_used: int        = 0

    try:
        async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
            for iteration in range(1, MAX_AGENT_ITERATIONS + 1):
                iterations_used = iteration
                t_iter_start    = time.time()

                print(f"[AGENT] Iteration {iteration}/{MAX_AGENT_ITERATIONS} — "
                      f"sending {len(messages)} messages to Ollama")

                ollama_resp = await client.post(
                    OLLAMA_CHAT_URL,
                    json={
                        "model":   OLLAMA_MODEL,
                        "messages": messages,
                        "tools":    URBANLENS_TOOLS,
                        "stream":   False,
                    },
                )
                ollama_resp.raise_for_status()
                resp_body   = ollama_resp.json()
                asst_msg    = resp_body.get("message", {})
                tool_calls  = asst_msg.get("tool_calls") or []
                asst_content = (asst_msg.get("content") or "").strip()

                t_iter = time.time() - t_iter_start
                print(f"[AGENT] Iteration {iteration} done in {t_iter:.2f}s. "
                      f"tool_calls={len(tool_calls)}, content_len={len(asst_content)}")

                # ---- No tool calls → LLM produced final text answer ----
                if not tool_calls:
                    final_response_text = asst_content
                    print(f"[AGENT] Final text answer received (iteration {iteration}).")
                    break

                # ---- Execute tool calls and build follow-up messages ----
                # Append the assistant's tool-call message to conversation
                messages.append({"role": "assistant", "content": asst_content,
                                  "tool_calls": tool_calls})

                for tc in tool_calls:
                    fn        = tc.get("function", {})
                    tool_name = fn.get("name", "")
                    tool_args = fn.get("arguments") or {}

                    # arguments may arrive as a JSON string in some Ollama builds
                    if isinstance(tool_args, str):
                        try:
                            tool_args = json.loads(tool_args)
                        except json.JSONDecodeError:
                            tool_args = {}

                    print(f"[AGENT]   -> Calling tool '{tool_name}' "
                          f"with args: {json.dumps(tool_args)}")
                    t_tool_start = time.time()

                    try:
                        tool_result = execute_tool(tool_name, tool_args)
                    except Exception as exc:
                        tool_result = {"error": str(exc)}
                        print(f"[AGENT]   [FAIL] Tool '{tool_name}' raised: {exc}")

                    t_tool = time.time() - t_tool_start
                    print(f"[AGENT]   [PASS] Tool '{tool_name}' returned in {t_tool:.2f}s")

                    # Record in trace (before truncating result for message)
                    tool_call_trace.append({
                        "step":       len(tool_call_trace) + 1,
                        "iteration":  iteration,
                        "tool":       tool_name,
                        "args":       tool_args,
                        "result":     tool_result,
                        "latency_s":  round(t_tool, 3),
                    })

                    # Feed result back to Ollama as a 'tool' role message
                    messages.append({
                        "role":    "tool",
                        "content": json.dumps(tool_result, default=str),
                    })

                # If we've exhausted max iterations, stop
                if iteration == MAX_AGENT_ITERATIONS:
                    print(f"[AGENT] Reached MAX_AGENT_ITERATIONS={MAX_AGENT_ITERATIONS}. "
                          "Stopping loop and returning last content.")
                    final_response_text = asst_content or (
                        "Agent reached maximum iterations without a final text answer."
                    )

    except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as exc:
        fallback_triggered = True
        print(f"[AGENT] Ollama unavailable: {exc}")
    except Exception as exc:
        fallback_triggered = True
        print(f"[AGENT] Unexpected error in agent loop: {exc}")
        import traceback; traceback.print_exc()

    # ------------------------------------------------------------------ #
    # Step 5: Fallback if Ollama was unreachable
    # ------------------------------------------------------------------ #
    if fallback_triggered or not final_response_text:
        final_response_text = (
            "UrbanLensAI agent unavailable — Ollama service not responding. "
            "Please ensure Ollama is running with llama3.2:3b loaded."
        )

    t_total = time.time() - t0
    tools_called = [t["tool"] for t in tool_call_trace]
    print(
        f"[AGENT] Complete. total={t_total:.2f}s | iterations={iterations_used} | "
        f"tools_called={tools_called} | fallback={fallback_triggered}"
    )

    # ------------------------------------------------------------------ #
    # Step 6: Return final answer + full tool_call_trace for the demo
    # ------------------------------------------------------------------ #
    return {
        "response":         final_response_text,
        "tool_call_trace":  tool_call_trace,
        "agent_iterations": iterations_used,
        "tools_called":     tools_called,
        "location":         {"lon": req.lon, "lat": req.lat, "location_id": location_id},
        "total_latency_s":  round(t_total, 3),
    }
