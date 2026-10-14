# UrbanLensAI: Architectural & Implementation Blueprint for Advanced Municipal Features

**Document Version**: 2.0  
**Project**: UrbanLensAI (Urban Heat Island Analytics & Decision Support for Pune Municipal Corporation — PMC)  
**Target Features**:
1. **Ward-Level Budget Allocator Simulator & Optimization Framework** (`/budget-allocator`)
2. **Interactive Model Reliability (Error) Map & Uncertainty Surfaces** (`/model-reliability`)

---

## 1. System Integration Overview

The proposed features expand UrbanLensAI from an analytical diagnostic tool into an **authoritative municipal capital allocation and scientific validation suite**.

```mermaid
flowchart TD
    subgraph Data_Layer ["Data & Model Foundation"]
        M1["Random Forest Regressor\n(100 Decision Trees)"]
        M2["15 PMC Wards Database\n(ward_summary)"]
        M3["Benchmarked Dataset\n(Landsat-8 vs Modeled LST)"]
        M4["15k Budget Training Dataset\n(ward_budget_allocator_dataset_15k.csv)"]
    end

    subgraph Backend_Engine ["FastAPI Backend Services"]
        B1["/api/budget-optimizer/solve\n(Scipy LP / Multi-Objective Knapsack)"]
        B2["/api/reliability/map-data\n(Tree Dispersion Std Dev + Residuals)"]
        B3["/api/reliability/point-inspect\n(100-Tree Histogram + 95% CI)"]
    end

    subgraph Frontend_UI ["React 19 Municipal Client"]
        F1["BudgetAllocator.tsx\n- Budget Slider (₹1Cr-₹50Cr)\n- Equity / Utilitarian Modes\n- Allocation Matrix & Ward Choropleth\n- Municipal PDF/CSV Export"]
        F2["ModelReliabilityMap.tsx\n- Confidence Surface (>85% Green)\n- Tree Variance Surface (σ °C)\n- Spatial Residual Hotspots\n- 100-Tree Inspector Drawer"]
    end

    M1 --> B1
    M2 --> B1
    M4 --> B1

    M1 --> B2
    M3 --> B2
    M1 --> B3

    B1 --> F1
    B2 --> F2
    B3 --> F2
```

---

## 2. Feature 1: Ward-Level Budget Allocator Simulator & Optimization Framework

### 2.1 Core Municipal Value Proposition
City engineers and PMC budget committees currently allocate heat mitigation budgets without quantitative spatial ROI. The **Budget Allocator Simulator** translates high-level capital allocations (e.g., ₹5 Crore to ₹50 Crore) into **ward-specific, multi-intervention capital allocation plans** that maximize thermal relief and protect vulnerable populations.

---

### 2.2 Intervention Unit Economics & Physical Constraints

Costs are benchmarked against the **Pune Climate Action Plan (PCAP)**, Smart City Mission guidelines, and CPWD Maharashtra schedules:

| Key | Intervention Name | Unit | Unit Cost (₹) | Gestation | Max Capacity Determinant | Primary Satellite Lever |
|---|---|---|---|---|---|---|
| `urban_forestry` | **Urban Afforestation & Miyawaki Pockets** | Hectares (`ha`) | ₹15.0 Lakhs / ha | 2.5 yrs | Open public land, canal banks, institutional campuses | $+\Delta\text{NDVI}$, $-\Delta\text{Built\_minus\_Green}$ |
| `cool_roofs` | **High-Albedo Cool Roof Coatings** | $10,000\,\text{m}^2$ (1 ha roof) | ₹12.0 Lakhs / 10k $\text{m}^2$ (₹120/$\text{m}^2$) | 2 weeks | Building rooftop footprint (dense slums & chawls) | $-\Delta\text{NDBI}$, albedo $\uparrow$ |
| `cool_pavements`| **Permeable & Cool Pavements** | Road km (`km`) | ₹28.0 Lakhs / km | 6 mos | Commercial arterial and pedestrian street network | $-\Delta\text{NDBI}$, thermal mass $\downarrow$ |
| `water_mist` | **Misting Nodes & Retention Wetlands** | Installation node | ₹8.5 Lakhs / node | 3 mos | Transit hubs, municipal gardens, riverfronts | $+\Delta\text{NDWI}$, evaporative cooling |
| `green_transit` | **Living Green Transit Shelters** | Shelter unit | ₹4.5 Lakhs / unit | 2 mos | PMPML bus stops and pedestrian crossings | Local micro-shade, commuter relief |

---

### 2.3 Mathematical Optimization Formulation

The solver formulates a **Constrained Multi-Choice Knapsack / Linear Program (LP)**:

#### Decision Variables:
$$x_{w, i} \ge 0 \quad (\text{Quantity of intervention } i \text{ deployed in ward } w)$$
where $w \in \{1 \dots 15\}$ (PMC administrative wards) and $i \in \{1 \dots 5\}$ (interventions).

#### Constraints:
1. **Total Budget Ceiling**:
   $$\sum_{w=1}^{15} \sum_{i=1}^5 x_{w, i} \cdot C_i \le B_{\text{total}} \quad (C_i \text{ is unit cost in ₹ Crores})$$
2. **Physical Ward Absorption Capacity**:
   $$0 \le x_{w, i} \le \text{MaxCapacity}_{w, i} \quad \forall w, i$$
3. **Inter-Ward Equity Constraint (Optional Toggle)**:
   Ensure high-priority wards (Priority Rank 1–5) receive at least $\alpha\%$ (e.g. 50%) of total capital:
   $$\sum_{w \in \text{TopWards}} \sum_{i=1}^5 x_{w, i} \cdot C_i \ge \alpha \cdot B_{\text{total}}$$

#### Objective Functions (Selectable Modes):
- **Mode A: Vulnerability-Weighted Relief (Equity First)**:
  $$\max \sum_{w=1}^{15} \left( \sum_{i=1}^5 x_{w, i} \cdot \kappa_{w, i} \right) \times \text{Population}_w \times \text{PriorityScore}_w$$
  *(Directs capital aggressively toward Kasba Peth, Bhavani Peth, Bibwewadi, and Yerawda).*
- **Mode B: Maximum Population Coverage (Utilitarian Mode)**:
  $$\max \sum_{w=1}^{15} \left( \sum_{i=1}^5 x_{w, i} \cdot \kappa_{w, i} \right) \times \text{Population}_w$$
  *(Directs capital toward massive population centers like Nagar Road and Kondhwa).*
- **Mode C: Pure Physical Cooling (Hotspot Elimination)**:
  $$\max \sum_{w=1}^{15} \sum_{i=1}^5 x_{w, i} \cdot \kappa_{w, i}$$
  *(Maximizes raw °C temperature drop regardless of population size).*

*(where $\kappa_{w, i}$ is the Random Forest model's marginal °C cooling coefficient per unit of intervention $i$ in ward $w$).*

---

### 2.4 Backend API Specification (`backend/main.py`)

#### 1. `POST /api/budget-optimizer/solve`
**Request Payload**:
```json
{
  "total_budget_cr": 25.0,
  "optimization_mode": "equity", // "equity" | "utilitarian" | "cooling"
  "equity_floor_pct": 50.0,
  "ward_inclusion": ["all"], // or array of ward_ids
  "intervention_weights": {
    "urban_forestry": 1.0,
    "cool_roofs": 1.0,
    "cool_pavements": 1.0,
    "water_mist_systems": 1.0,
    "green_transit_shelters": 1.0
  }
}
```

**Response Payload**:
```json
{
  "summary": {
    "total_budget_requested_cr": 25.0,
    "total_budget_allocated_cr": 24.96,
    "city_average_cooling_c": 1.42,
    "total_person_degrees_relieved": 6428500,
    "vulnerable_persons_protected": 1820400,
    "cost_per_person_degree_inr": 38.82,
    "top_funded_ward": "Admin Ward 08 KasbaVishrambaugwada"
  },
  "ward_allocations": [
    {
      "ward_id": "admin-ward-08-kasbavishrambaugwada",
      "ward_name": "Admin Ward 08 KasbaVishrambaugwada",
      "priority_rank": 1,
      "allocated_budget_cr": 4.12,
      "cooling_achieved_c": 1.84,
      "post_intervention_lst_c": 35.31,
      "person_degrees_relieved": 216190,
      "investments": {
        "cool_roofs": { "units_10k_sqm": 22.5, "cost_cr": 2.70 },
        "urban_forestry": { "units_ha": 3.0, "cost_cr": 0.45 },
        "green_transit_shelters": { "units": 21, "cost_cr": 0.97 }
      }
    }
  ]
}
```

---

### 2.5 Frontend UI Design (`frontend/src/pages/BudgetAllocator.tsx`)

1. **Top Configuration Bar**:
   - Budget Slider: Range ₹1.0 Cr to ₹50.0 Cr with step ₹0.5 Cr (Quick Presets: ₹5 Cr Pilot, ₹15 Cr Ward Action, ₹30 Cr Municipal Plan, ₹50 Cr Full Resilience).
   - Strategy Segmented Control: `[ Equity-First (Vulnerable) | Population Scale | Heat Dome Elimination ]`.
   - "Solve Optimal Allocation" Action Button with micro-latency feedback.
2. **Key Metric Summary Cards**:
   - Total Capital Deployed (₹ Cr)
   - City Average Temperature Drop (-°C)
   - Person-Degrees of Thermal Distress Relieved
   - Cost Effectiveness (₹ per Person-Degree)
3. **Split-Screen Interactive Workspace**:
   - **Left**: Interactive 15-Ward Choropleth Map colored by cooling relief achieved or budget density. Clicking a ward opens its itemized bill of materials.
   - **Right**: Stacked Bar Chart & Allocation Matrix showing the funding mix per ward (Green for forestry, Blue for roofs, Gray for pavements, Cyan for mist, Emerald for transit).
4. **Action & Export Drawer**:
   - "Download Municipal Investment Plan (CSV / PDF Summary)".
   - "Commit to What-If Simulator" (transfers the selected ward's intervention parameters into the existing What-If page).

---

## 3. Feature 2: Interactive Model Reliability (Error) Map & Uncertainty Surfaces

### 3.1 Scientific Foundation: Random Forest Epistemic Uncertainty

Traditional ML displays point predictions without communicating confidence. In urban decision-making, municipal engineers must know **where the model is certain vs. where complex terrain or sensor noise introduces prediction variance**.

Because UrbanLensAI's model is a **Random Forest Regressor of 100 decision trees** (`models/urbanlens_rf_deploy_model.pkl`), we extract ground-truth uncertainty mathematically:

```mermaid
flowchart LR
    A["Grid Feature Vector x\n(NDVI, NDBI, Elev, Pop)"] --> B["100 Independent Decision Trees\nt = 1 ... 100"]
    B --> C["Tree 1: 37.2°C\nTree 2: 37.8°C\n...\nTree 100: 36.9°C"]
    C --> D["Mean Prediction μ(x)\n37.3°C (Predicted LST)"]
    C --> E["Ensemble Variance σ(x)\nStandard Deviation across 100 Trees"]
    F["Landsat Observed LST y(x)"] --> G["Empirical Residual\n|y(x) - μ(x)|"]
    E --> H["Composite Reliability Score\nConfidence ∈ [0, 100%]"]
    G --> H
```

#### 1. Ensemble Tree Variance ($\sigma$ in °C):
For any spatial location $x$:
$$\hat{\mu}(x) = \frac{1}{100} \sum_{t=1}^{100} \hat{y}_t(x) \quad (\text{Ensemble Mean LST})$$
$$\sigma(x) = \sqrt{\frac{1}{100} \sum_{t=1}^{100} (\hat{y}_t(x) - \hat{\mu}(x))^2} \quad (\text{Tree Disagreement / Epistemic Variance})$$
- Where $\sigma(x) < 0.35^\circ\text{C}$: All trees converge on high-confidence predictions.
- Where $\sigma(x) > 0.85^\circ\text{C}$: Trees split divergent paths (unusual land-cover mixtures, steep slopes).

#### 2. Spatial Empirical Residuals:
Using the ground-truth benchmarked satellite validation set ([`data/UrbanLensAI_Pune_Dataset_Benchmarked.csv`](file:///c:/Users/Pranav/OneDrive/Desktop/Documents/UrbanlensAI/data/UrbanLensAI_Pune_Dataset_Benchmarked.csv)):
$$\text{Residual}(x) = | \text{Observed Landsat LST}(x) - \hat{\mu}(x) |$$

#### 3. Composite Confidence Surface ($0 - 100\%$):
$$\text{Confidence}(x) = \text{clip}\left(100 \times \left(1.0 - 0.55 \cdot \frac{\text{Residual}(x)}{3.5} - 0.45 \cdot \frac{\sigma(x)}{1.2}\right), 0, 100\right)$$
- **High Confidence ($\ge 85\%$)**: Green hue. Safe for immediate civil capital expenditure.
- **Moderate Confidence ($70 - 84\%$)**: Yellow/Amber hue. Good model agreement, slight variance.
- **Uncertainty Warning ($< 70\%$)**: Magenta/Red hue. Extreme terrain or atypical micro-features requiring ground-truth sensor verification.

---

### 3.2 Backend API Specification

#### 1. `GET /api/reliability/map-data`
Returns pre-computed spatial uncertainty points across Pune's grid (using fast in-memory caching or SQLite index):
```json
{
  "total_points": 11000,
  "mean_tree_std_c": 0.41,
  "mean_residual_c": 0.72,
  "high_confidence_pct": 86.4,
  "points": [
    {
      "lon": 73.8533,
      "lat": 18.5115,
      "predicted_lst": 37.15,
      "actual_lst": 36.98,
      "residual": 0.17,
      "tree_std": 0.28,
      "confidence": 92.4,
      "confidence_tier": "high"
    }
  ]
}
```

#### 2. `GET /api/reliability/point-inspect?lon=73.8533&lat=18.5115`
Performs an on-demand deep-dive inspection:
```json
{
  "location": { "lon": 73.8533, "lat": 18.5115, "ward_name": "Admin Ward 08 KasbaVishrambaugwada" },
  "stats": {
    "mean_pred_lst": 37.15,
    "tree_std_dev": 0.28,
    "confidence_interval_95": [36.60, 37.70],
    "min_tree_pred": 36.42,
    "max_tree_pred": 37.89
  },
  "tree_distribution_histogram": {
    "bins": [36.4, 36.7, 37.0, 37.3, 37.6, 37.9],
    "counts": [8, 24, 45, 18, 5]
  },
  "top_drivers_of_uncertainty": [
    { "feature": "NDBI_nbhd16_std", "impact": "High local variation in building density" },
    { "feature": "Slope", "impact": "Steep incline induces shadowing" }
  ]
}
```

---

### 3.3 Frontend UI Design (`frontend/src/pages/ModelReliabilityMap.tsx`)

1. **Interactive Leaflet Surface Layer Switcher**:
   - **Mode 1: Confidence Quality Index** (Choropleth/Heatmap with High=Green, Moderate=Yellow, Low=Red).
   - **Mode 2: Tree Dispersion Variance ($\sigma$ in °C)** (Reveals tree disagreement across complex microclimates).
   - **Mode 3: Spatial Error Residuals ($|y - \hat{y}|$)** (Highlights spatial clusters of Landsat deviation).
   - **Mode 4: Bivariate Reliability Mask** (Overlays temperature hotspots with a hatched pattern where uncertainty $> \text{threshold}$).
2. **Point Inspector Drawer**:
   - Clicking anywhere on the map opens an analytical inspection drawer.
   - Renders a 100-tree distribution histogram (showing the spread across all 100 estimators).
   - Displays the **95% Confidence Interval** (e.g. $37.2^\circ\text{C} \pm 0.55^\circ\text{C}$).
3. **Ward Reliability Summary Table**:
   - Ranked list of 15 wards by model trustworthiness:
     1. Kasba Vishrambaugwada: 93.1% Reliability
     2. Bhavani Peth: 91.8% Reliability
     ...
     15. Katraj / Sinhagad Ridges: 76.4% Reliability (Steep slope variance).
4. **Planner Filter Slider**:
   - Slider: "Filter out pixels with confidence below $X\%$ (e.g. 80%)" to isolate high-trust zones for municipal reporting.

---

## 4. File Modification & Architecture Blueprint

```
UrbanlensAI/
├── backend/
│   ├── main.py                          [Add /api/budget-optimizer and /api/reliability routes]
│   └── budget_optimizer.py             [NEW: Scipy LP and multi-objective optimization engine]
├── database/
│   ├── db_utils.py                      [Add get_reliability_grid, get_point_tree_distribution]
│   └── precompute_reliability_grid.py   [NEW: Evaluates all 100 trees over 11,000 grid points]
├── data/
│   ├── ward_budget_allocator_dataset.json   [EXISTING: 15-ward catalog]
│   ├── ward_budget_allocator_dataset_15k.csv[EXISTING: 15,000 scenario ML dataset]
│   └── reliability_grid_cache.json     [NEW: Pre-computed tree std & residuals for grid]
├── frontend/
│   ├── src/
│   │   ├── api/api.ts                   [Add solveBudgetOptimization, getReliabilityMap, inspectReliabilityPoint]
│   │   ├── App.tsx                      [Register /budget-allocator and /model-reliability routes]
│   │   ├── components/Sidebar.tsx       [Add navigation links with Landmark and Activity icons]
│   │   └── pages/
│   │       ├── BudgetAllocator.tsx      [NEW: Municipal budget optimizer interface]
│   │       ├── BudgetAllocator.module.css
│   │       ├── ModelReliabilityMap.tsx  [NEW: Uncertainty, variance, and error map]
│   │       └── ModelReliabilityMap.module.css
└── docs/
    ├── ward_budget_allocator_methodology.md
    └── model_reliability_methodology.md [NEW: Mathematical proof and uncertainty calibration]
```

---

## 5. Phased Implementation Roadmap

1. **Phase 1: Backend Optimization Engine & Uncertainty Matrix Pipeline**
   - Write `backend/budget_optimizer.py` using `scipy.optimize.linprog` to solve LP and knapsack allocations.
   - Write `database/precompute_reliability_grid.py` to extract all 100 trees from `models/urbanlens_rf_deploy_model.pkl` and generate spatial uncertainty points.
   - Expose endpoints in `backend/main.py`.

2. **Phase 2: Budget Allocator Dashboard (`BudgetAllocator.tsx`)**
   - Implement budget sliders, allocation strategy toggles, and ward choropleth.
   - Build stacked allocation chart and bill of materials matrix.
   - Add CSV municipal investment export.

3. **Phase 3: Interactive Model Reliability Map (`ModelReliabilityMap.tsx`)**
   - Implement Leaflet canvas layer for fast rendering of 11,000 confidence points.
   - Build layer switcher (Confidence % vs Tree Std Dev vs Residual Error).
   - Implement interactive point click inspector with tree histogram and 95% CI.

4. **Phase 4: Navigation, Testing & Build Verification**
   - Wire routes into `App.tsx` and `Sidebar.tsx`.
   - Run typecheck and `npm run build` to verify zero frontend regression.
   - Commit and push to GitHub.
