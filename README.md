# UrbanLensAI — Pune Urban Heat Island Digital Twin & Decision Support System

**UrbanLensAI** is a full-stack Urban Heat Island (UHI) analytics, 3D geospatial visualization, and municipal decision-support platform for **Pune, India**. It models Land Surface Temperature (LST) across **555,939** 30 m-resolution grid locations and **15 Pune Municipal Corporation (PMC) administrative wards**, combining machine learning, SHAP explainability, counterfactual scenario simulation, municipal cooling budget optimization, real-time environmental telemetry, and a tool-calling AI assistant.

---

## Key Capabilities

- **3D Urban Digital Twin**: Interactive CesiumJS view of Pune's 15 PMC wards and enriched 3D building footprints colored by Land Surface Temperature, with solar/wind microclimate controls and an executive KPI dashboard.
- **SHAP Heat Driver Explainability**: Pixel- and ward-level attribution using `shap.TreeExplainer` over a 100-tree Random Forest model trained on 25 spectral, terrain, land-cover, population, and neighbourhood features.
- **What-If Thermal Simulation**: Counterfactual intervention simulator (`NDVI` vegetation and `NDBI` built-up adjustments) evaluating baseline and perturbed states through an identical feature-generation pipeline (recomputing derived interactions and local 16-neighbour statistics).
- **Municipal Budget Allocator**: Multi-objective capital allocation across Pune's 15 wards and 5 cooling interventions (`urban_forestry`, `cool_roofs`, `cool_pavements`, `water_mist`, `green_transit`) benchmarked to Pune Climate Action Plan (PCAP) unit economics.
- **Real-Time Weather, Air Quality & Satellite Telemetry**: Live 2 m air temperature & solar radiation (Open-Meteo), PM2.5/AQI station readings (OpenAQ v3), Sentinel-2 L2A / NASA MODIS MYD13A1 vegetation indices, 15-minute APScheduler cache pre-warming, and WebSocket hotspot updates (`/ws/live-map`).
- **Agentic AI Assistant**: Grounded multi-turn tool-calling assistant (`POST /chat`) powered by local Ollama (`llama3.2:latest` for tool calling, `gemma3:4b` for conversational replies).

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 19, TypeScript, Vite 8 (`vite-plugin-cesium`), React Router 7, CSS Modules, Oxlint |
| **3D & 2D GIS** | CesiumJS (`cesium`), Leaflet (`leaflet`, `react-leaflet`), Turf.js (`@turf/turf`) |
| **Frontend Auth & HTTP** | Supabase JS (`@supabase/supabase-js` with `sessionStorage`), Axios, Lucide React |
| **Backend** | FastAPI, Uvicorn (ASGI), Pydantic, Cachetools (`TTLCache`), HTTPX, APScheduler |
| **ML & Geospatial** | scikit-learn (`RandomForestRegressor`), SHAP (`TreeExplainer`), joblib, Pandas, NumPy, GeoPandas, Shapely |
| **Satellite & External APIs** | Open-Meteo API, OpenAQ v3 API, Copernicus Data Space / Sentinel Hub SDK, NASA MODIS HDF4 (`pyhdf`), Ollama |
| **Database** | Hosted Supabase PostgreSQL + PostGIS (`GIST` spatial index & KNN RPC functions) |

---

## Dashboard Pages

All dashboard routes are protected by Supabase Authentication (`/login`, `/signup`) via `ProtectedRoute` in [frontend/src/App.tsx](frontend/src/App.tsx) and navigated from [frontend/src/components/Sidebar.tsx](frontend/src/components/Sidebar.tsx):

| Sidebar Label | Route | Component | Purpose |
|---|---|---|---|
| **Master Overview** | `/` | `DigitalTwin3D.tsx` | Executive KPIs, 3D CesiumJS city twin, 15 PMC ward boundaries, building extrusions, solar/wind simulation, ward inspector, live telemetry, charts, and inline AI chat |
| **3D Digital Twin** | `/3d-digital-twin` | `DigitalTwinPage.tsx` | Fullscreen mode of the 3D CesiumJS Digital Twin |
| **Ward Area Analysis** | `/area-analysis` | `AreaAnalysis.tsx` | Ward-level LST, NDVI/NDBI, population, area ($\text{km}^2$), live air temp, OpenAQ AQI, ward model reliability summary, and plain-English SHAP drivers |
| **Comparative Assessment** | `/compare-areas` | `CompareAreas.tsx` | Side-by-side multi-metric comparison of 2 or 3 PMC wards |
| **What-If Scenario Tool** | `/what-if` | `WhatIfSimulation.tsx` | Interactive NDVI & NDBI delta simulator displaying Baseline LST, Simulated LST, Predicted Temperature Change (Ensemble Mean), Changes Applied (deltas), and SHAP Top Factors |
| **Budget Allocator** | `/budget-allocator` | `BudgetAllocator.tsx` | Interactive Leaflet ward map, 4 optimization modes (`equity`, `vulnerable`, `utilitarian`, `cooling`), intervention weights/caps, and CSV export |
| **Ask UrbanLensAI** | `/ask-urbanlensai` | `AskUrbanLensAI.tsx` | Conversational heat-analytics assistant with suggested prompts and backend tool-call trace inspection |

> Unmatched routes redirect cleanly to `/`. Dedicated Heat Hotspots and Model Reliability pages were removed from the frontend dashboard, while backend `/hotspots` and `/reliability/*` endpoints remain available for internal services and Ward Area Analysis summaries.

---

## Backend API & Modules

### Core Service (`backend/main.py`)
- **Health & Lookup**: `GET /health`, `GET /`, `GET /nearest`, `GET /map-data`, `GET /buildings-3d`
- **Inference, SHAP & Simulation**: `GET /predict/{location_id}`, `GET /explain/{location_id}`, `POST /simulate`, `GET /hotspots`
- **PMC Wards**: `GET /wards`, `GET /wards/{ward_id}`, `GET /wards/geojson`, `GET /wards/locate`, `GET /wards/live-temperature`
- **Cache Controls**: `POST /wards/cache/invalidate`, `POST /wards/live-temperature/cache/invalidate`, `POST /realtime/cache/invalidate`
- **Real-Time & Satellite**: `GET /predict/realtime/{location_id}`, `GET /hotspots/realtime`, `GET /wards/air-quality`, `GET /satellite/ndvi`, `GET /satellite/modis-stats`, `WS /ws/live-map`
- **Agentic Chat**: `POST /chat` (resolves `location_id` via PostGIS KNN, then lets Ollama invoke `get_prediction`, `get_explanation`, `simulate_scenario`, and `get_hotspots`)

### Sub-Routers & Integrations
- `backend/budget_routes.py` & `backend/budget_optimizer.py` — `GET /api/budget-optimizer/catalog`, `POST /api/budget-optimizer/solve`
- `backend/reliability_routes.py` — `GET /reliability/summary`, `GET /reliability/map`, `GET /reliability/wards`, `GET /reliability/ward/{ward_id}`
- `backend/rt_features.py` — Open-Meteo real-time atmospheric fetcher (10-min `TTLCache`)
- `backend/air_quality.py` — OpenAQ v3 fetcher + India NAAQ AQI categorization (30-min `TTLCache`)
- `backend/satellite_features.py` — Copernicus Sentinel-2 Process API & local NASA MODIS `MYD13A1` HDF4 reader (24-hr `TTLCache`)

---

## ML Pipeline & Database

- **Model (`models/`)**:
  - `urbanlens_rf_deploy_model.pkl` — 100-tree `RandomForestRegressor`
  - `urbanlens_feature_cols_final.pkl` — 25 features (`NDVI`, `NDBI`, `NDWI`, `Elevation`, `Slope`, `Population_corrected`, ESA CCI land-cover classes `LC_10`–`LC_80`, interaction terms `NDVI_NDBI_interact`, `Built_minus_Green`, `Elev_Slope_interact`, `dist_from_center`, `k=16` neighbourhood means/std, and wider-neighbourhood means)
  - `simulation_module.py` — `simulate_from_context()` and `simulate_scenario()` ensure baseline and simulated rows share the exact same feature-building pipeline, recomputing dependent interactions and local 16-neighbour features when `affect_neighbours=True`.
- **Database (`database/`)**:
  - `schema_postgres.sql` — `locations`, `predictions`, `explanations`, `simulations`, `hotspots` tables + PostGIS geometry trigger, GIST spatial index, and RPCs (`nearest_location`, `get_neighbours`, `get_hotspots_ranked`)
  - `schema_ward_summary.sql` — `ward_summary` table with ward priority score:
    `0.40 * norm(mean_predicted_lst) + 0.35 * norm(1 - mean_ndvi) + 0.25 * norm(mean_population)`
  - `db_utils.py` — Singleton Supabase client with IPv4 PostgREST transport, lazy model/SHAP loading, and shared `_build_feature_row` context builder.

---

## Repository Structure

```text
URBANLENS/
├── backend/                  # FastAPI app, routers, budget optimizer, live API fetchers
│   ├── main.py
│   ├── budget_routes.py
│   ├── budget_optimizer.py
│   ├── reliability_routes.py
│   ├── rt_features.py
│   ├── air_quality.py
│   ├── satellite_features.py
│   └── requirements.txt
├── database/                 # Supabase/PostGIS schemas, data builders, and db_utils.py
├── docs/                     # Methodology notes and benchmark reports
├── frontend/                 # React + TypeScript + Vite + CesiumJS + Leaflet SPA
├── models/                   # Trained RF model, feature list, SHAP explainer, simulation module
├── data/                     # Ward GeoJSON, enriched 3D buildings, MODIS HDF4 tiles, datasets
└── .env.example              # Backend & real-time API environment template
```

---

## Local Setup & Running

### 1. Environment Variables
- **Root `.env`** (copy from `.env.example`):
  Configure `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and optional real-time API keys (`SENTINEL_HUB_CLIENT_ID`, `SENTINEL_HUB_CLIENT_SECRET`, `NASA_EARTHDATA_TOKEN`, `OPENAQ_API_KEY`).
- **Frontend `frontend/.env`**:
  Configure `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, and optionally `VITE_API_BASE_URL` (defaults to `http://localhost:8000`).

### 2. Database Setup (Supabase)
Run `database/schema_postgres.sql` and `database/schema_ward_summary.sql` in your Supabase SQL Editor, then populate tables using the scripts in `database/`.

### 3. Run the Backend
```powershell
pip install -r backend/requirements.txt
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```
*(Optional for `/chat` AI assistant: ensure local Ollama is running at `http://127.0.0.1:11434` with `llama3.2:latest` and `gemma3:4b` pulled.)*

### 4. Run the Frontend
```powershell
cd frontend
npm install
npm run dev
```
The dashboard launches at `http://localhost:5173`.

### 5. Frontend Typecheck, Lint & Production Build
```powershell
cd frontend
npx tsc --noEmit -p tsconfig.app.json
npx oxlint src/
npm run build
```

---

## Additional Documentation

See [docs/](docs/) for detailed methodology reports:
- [docs/digital_twin_data_layer.md](docs/digital_twin_data_layer.md)
- [docs/ward_methodology.md](docs/ward_methodology.md)
- [docs/ward_budget_allocator_methodology.md](docs/ward_budget_allocator_methodology.md)
- [docs/model_reliability_methodology.md](docs/model_reliability_methodology.md)
- [docs/live_temperature_note.md](docs/live_temperature_note.md)
