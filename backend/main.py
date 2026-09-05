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
