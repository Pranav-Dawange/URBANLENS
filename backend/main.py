from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import sys
import os
import time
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

@app.on_event("startup")
async def startup_event():
    print("Starting up: Preloading model and explainer...")
    # Trigger lazy loading of the model so the first request is fast
    dbu._get_model()
    print("Model preloaded successfully.")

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
