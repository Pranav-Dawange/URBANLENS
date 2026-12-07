# UrbanLensAI Frontend

React + TypeScript + Vite single-page dashboard for the **UrbanLensAI** Pune Urban Heat Island Digital Twin. See the root [README.md](../README.md) for full backend, ML, and database setup instructions.

---

## Frontend Tech Stack

- **Core**: React `19.2.8`, TypeScript `~6.0.2`, Vite `8.2.2`, React Router DOM `7.18.3`
- **3D & 2D Mapping**: `cesium` `1.145.0` (`vite-plugin-cesium`), `leaflet` `1.9.4`, `react-leaflet` `5.0.0`, `@turf/turf` `7.4.0`
- **API & Auth**: `axios` `1.20.0`, `@supabase/supabase-js` `2.116.0` (session stored in `window.sessionStorage`)
- **UI & Linting**: `lucide-react` `1.45.0`, CSS Modules (`*.module.css`), `oxlint` `1.79.0`

---

## Routes & Pages

Configured in [src/App.tsx](src/App.tsx) and [src/components/Sidebar.tsx](src/components/Sidebar.tsx):

### Public Auth Routes
- `/login` ([src/pages/LoginPage.tsx](src/pages/LoginPage.tsx))
- `/signup` ([src/pages/SignupPage.tsx](src/pages/SignupPage.tsx))

### Protected Dashboard Routes (`ProtectedRoute`)
1. `/` — **Master Overview** ([src/pages/DigitalTwin3D.tsx](src/pages/DigitalTwin3D.tsx)): Executive KPIs, CesiumJS 3D globe with 15 PMC wards & 3D buildings colored by LST, solar/wind microclimate controls, inspector tabs, live weather/AQI/NDVI telemetry, top-5 hottest areas, charts, and inline AI chat.
2. `/3d-digital-twin` — **3D Digital Twin** ([src/pages/DigitalTwinPage.tsx](src/pages/DigitalTwinPage.tsx)): Fullscreen 3D Digital Twin view.
3. `/area-analysis` — **Ward Area Analysis** ([src/pages/AreaAnalysis.tsx](src/pages/AreaAnalysis.tsx)): Per-ward thermal, land-cover, live air temperature, OpenAQ air quality, ward model reliability summary, and SHAP heat-driver explanations.
4. `/compare-areas` — **Comparative Assessment** ([src/pages/CompareAreas.tsx](src/pages/CompareAreas.tsx)): Side-by-side comparison across 2–3 PMC wards.
5. `/what-if` — **What-If Scenario Tool** ([src/pages/WhatIfSimulation.tsx](src/pages/WhatIfSimulation.tsx)): Ward-level NDVI and NDBI counterfactual simulation displaying Baseline LST, Simulated LST, Predicted Temperature Change (Ensemble Mean), Changes Applied (deltas), and SHAP Top Factors Driving Simulated Temperature.
6. `/budget-allocator` — **Budget Allocator** ([src/pages/BudgetAllocator.tsx](src/pages/BudgetAllocator.tsx)): Interactive Leaflet ward map and multi-mode cooling capital allocation optimizer with CSV export.
7. `/ask-urbanlensai` — **Ask UrbanLensAI** ([src/pages/AskUrbanLensAI.tsx](src/pages/AskUrbanLensAI.tsx)): Conversational AI assistant connected to `/chat` with tool-call trace details.

Unmatched routes (`*`) redirect to `/`. Dedicated Heat Hotspots and Model Reliability pages have been removed from the dashboard navigation and router, and the What-If Scenario Tool displays clean core results without the tree-spread / previous-run comparison info blocks.

---

## Environment Configuration (`frontend/.env`)

```env
VITE_SUPABASE_URL=https://your-project.supabase.co
VITE_SUPABASE_ANON_KEY=your-publishable-anon-key
VITE_API_BASE_URL=http://localhost:8000
```

> All backend HTTP calls are centralized in [src/api/api.ts](src/api/api.ts). In Vite dev (`vite.config.ts`), `/api/*` also proxies to `http://localhost:8000`.

---

## Scripts

Run inside `frontend/`:

```powershell
# Install dependencies
npm install

# Start Vite dev server (http://localhost:5173)
npm run dev

# Type-check TypeScript
npx tsc --noEmit -p tsconfig.app.json

# Production build (runs tsc -b && vite build)
npm run build

# Preview production build
npm run preview

# Lint source files (target src/ to skip bundled Cesium static assets)
npx oxlint src/
```
