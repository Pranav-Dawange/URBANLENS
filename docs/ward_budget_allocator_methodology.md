# Ward-Level Budget Allocator & Optimization Framework — Methodology

**UrbanLensAI Civil Cooling Investment Simulator**  
Document version: 1.0 | City: Pune, Maharashtra, India (PMC Limits)  
Reference Model: Random Forest Regressor (`models/urbanlens_rf_deploy_model.pkl`)

---

## 1. Executive Summary & Objective

The **Ward-Level Budget Allocator Simulator** is an optimization decision-support module designed for municipal authorities (such as the Pune Municipal Corporation — PMC, Urban Local Bodies, and Disaster Management Authorities). 

While UrbanLensAI's `/what-if` simulator models single-point environmental deltas, the **Budget Allocator Simulator** translates high-level municipal capital expenditure budgets (e.g., ₹5 Crore to ₹50 Crore) into **targeted, multi-ward civil cooling investment packages** across Pune's 15 administrative wards.

The framework optimizes the allocation of finite public capital across five distinct civil cooling interventions to maximize:
1. **Population-Weighted Thermal Relief** ($\text{Person-Degrees} = \sum \Delta T_w \times \text{Population}_w$)
2. **Equity-Weighted Vulnerability Mitigation** ($\sum \Delta T_w \times \text{Population}_w \times \text{PriorityScore}_w$)
3. **High-Priority Heat Dome Elimination** (Ensuring the most severe heat hotspots in Kasba Peth, Bhavani Peth, Bibwewadi, and Yerawda receive prioritized relief).

---

## 2. Alignment with UrbanLensAI Machine Learning Pipeline

The synthetic dataset directly inherits from and reflects the core models and data pipelines of the UrbanLensAI project:

| Project Component | Integration with Budget Allocator |
|-------------------|-----------------------------------|
| **PMC Ward Geometries** (`data/pune-admin-wards.geojson`) | All 15 PMC administrative wards with exact spatial boundaries, centroids, and areas. |
| **Ward Summary Table** (`database/ward_summary`) | Real baseline values for `mean_predicted_lst`, `mean_ndvi`, `mean_ndbi`, `mean_population`, and `priority_score`. |
| **Random Forest Regressor** (`models/urbanlens_rf_deploy_model.pkl`) | Empirical cooling response curves ($\Delta\text{LST}$ per unit of $\Delta\text{NDVI}$, $\Delta\text{NDBI}$, $\Delta\text{NDWI}$, and $\Delta\text{Built\_minus\_Green}$) evaluated across each ward's feature space. |
| **SHAP Explainer** (`models/urbanlens_shap_explainer.pkl`) | Verified that `NDBI_nbhd16_mean`, `Built_minus_Green`, and `NDVI_nbhd16_mean` are the dominant drivers of surface temperature. |

---

## 3. Civil Cooling Intervention Catalog & Unit Economics

Costing and gestation parameters are benchmarked against the **Pune Climate Action Plan (PCAP)**, **PMC Smart City Mission guidelines**, and standard CPWD (Central Public Works Department) Delhi/Maharashtra schedule of rates.

| Intervention ID | Intervention Name | Unit | Unit Cost (₹ Lakhs) | Unit Cost (₹ Cr) | Gestation | Primary Satellite Lever | Key Co-Benefits |
|-----------------|-------------------|------|---------------------|------------------|-----------|------------------------|-----------------|
| `urban_forestry` | **Urban Afforestation & Miyawaki Pockets** | Hectares (`ha`) | ₹15.0 L | ₹0.15 Cr | 2.5 Years | $\Delta\text{NDVI} > 0$, $\Delta\text{Built\_minus\_Green} < 0$ | Air purification (AQI), biodiversity, stormwater infiltration |
| `cool_roofs` | **Cool Roofs & Solar Reflective Coatings** | $10,000\,\text{m}^2$ (1 ha roof) | ₹12.0 L | ₹0.12 Cr | 0.1 Years | $\Delta\text{NDBI} < 0$, $\Delta\text{Built\_minus\_Green} < 0$ | Immediate indoor thermal comfort, 15-25% AC load reduction |
| `cool_pavements` | **Permeable & Reflective Pavements** | Street Km (`km`) | ₹28.0 L | ₹0.28 Cr | 0.5 Years | $\Delta\text{NDBI} < 0$, albedo $\uparrow$ | Reduced heat retention, pedestrian thermal comfort, flood mitigation |
| `water_mist_systems` | **Retention Ponds & Micro-Mist Hubs** | Site (`nodes`) | ₹8.5 L | ₹0.085 Cr | 0.3 Years | $\Delta\text{NDWI} > 0$ | Local evaporative cooling (-2 to -4°C locally), public spaces |
| `green_transit_shelters`| **Green Living Transit Shelters** | Shelter (`units`) | ₹4.5 L | ₹0.045 Cr | 0.2 Years | $\Delta\text{NDVI} > 0$ | Direct commuter relief at transit hubs, urban aesthetics |

---

## 4. Ward Physical Feasibility & Typology Calibration

Different wards possess vastly different physical spatial constraints:
- **Dense Historic Core (e.g., Kasba Peth, Bhavani Peth):** Extremely high population density (>29,000/km²), narrow streets, almost no open ground for large parks. Physical capacity is heavily skewed towards **Cool Roofs** and **Green Transit Shelters**.
- **Commercial & Suburban Sprawl (e.g., Hadapsar, Yerawda, Bibwewadi):** High surface heat (38.3°C+), mixed industrial/residential, broad avenues and open parcels. High capacity for **Miyawaki Urban Forests** and **Cool Pavements**.
- **Peripheral & Large Riverine Wards (e.g., Aundh, Nagar Road):** Vast geographic footprint (>25 km²), substantial riparian buffer zones suitable for **Urban Water Bodies**, **Canal Buffers**, and **Large-scale Afforestation**.

---

## 5. Mathematical Optimization Formulation

The Budget Allocator solves a constrained **Multi-Choice Knapsack / Linear Program (LP)**:

### Decision Variables:
$$x_{w, i} \ge 0$$
The quantity of intervention $i \in \{1 \dots 5\}$ allocated to ward $w \in \{1 \dots 15\}$.

### Constraints:
1. **Total Budget Constraint:**
   $$\sum_{w=1}^{15} \sum_{i=1}^{5} x_{w, i} \cdot C_i \le B_{\text{total}}$$
   *(where $C_i$ is the unit cost in ₹ Crores, and $B_{\text{total}}$ is the user-selected budget)*.

2. **Ward Capacity Limits:**
   $$0 \le x_{w, i} \le \text{MaxCapacity}_{w, i} \quad \forall w, i$$

3. **Per-Ward Allocation Bounds (Optional):**
   $$B_{\text{min}, w} \le \sum_{i=1}^5 x_{w, i} \cdot C_i \le B_{\text{max}, w}$$

### Objective Functions:

- **Mode A: Maximize Heat Vulnerability Relief (Equity Mode)**
  $$\max \sum_{w=1}^{15} \left( \sum_{i=1}^5 x_{w, i} \cdot \kappa_{w, i} \right) \times \text{Population}_w \times \text{PriorityScore}_w$$
  *(where $\kappa_{w, i}$ is the RF-derived marginal °C cooling per unit of intervention $i$ in ward $w$)*.

- **Mode B: Maximize Total Population Relief (Utilitarian Mode)**
  $$\max \sum_{w=1}^{15} \left( \sum_{i=1}^5 x_{w, i} \cdot \kappa_{w, i} \right) \times \text{Population}_w$$

- **Mode C: Maximize Mean Temperature Reduction (Physical Cooling Mode)**
  $$\max \sum_{w=1}^{15} \sum_{i=1}^5 x_{w, i} \cdot \kappa_{w, i}$$

---

## 6. Generated Files & Data Schema

The dataset is generated via [`database/generate_budget_allocator_dataset.py`](file:///c:/Users/Pranav/OneDrive/Desktop/Documents/UrbanlensAI/database/generate_budget_allocator_dataset.py) and stored in:
- [`data/ward_budget_allocator_dataset.json`](file:///c:/Users/Pranav/OneDrive/Desktop/Documents/UrbanlensAI/data/ward_budget_allocator_dataset.json): Hierarchical JSON payload optimized for frontend dashboards and API consumption.
- [`data/ward_budget_allocator_dataset.csv`](file:///c:/Users/Pranav/OneDrive/Desktop/Documents/UrbanlensAI/data/ward_budget_allocator_dataset.csv): 15 rows $\times$ 41 columns tabular dataset with all baselines, capacity boundaries, and cooling sensitivities.

---

## 7. High-Volume ML Training Dataset (15,000 Scenarios)

To enable training of machine learning surrogates, neural networks, policy optimizers, or reinforcement learning agents, we provide a scaled dataset generated via [`database/generate_15k_budget_simulation_dataset.py`](file:///c:/Users/Pranav/OneDrive/Desktop/Documents/UrbanlensAI/database/generate_15k_budget_simulation_dataset.py):

- **File**: [`data/ward_budget_allocator_dataset_15k.csv`](file:///c:/Users/Pranav/OneDrive/Desktop/Documents/UrbanlensAI/data/ward_budget_allocator_dataset_15k.csv)
- **Dimensions**: 15,000 rows $\times$ 43 columns (4.76 MB)
- **Sampling Distribution**: 1,000 distinct allocation scenarios for each of the 15 PMC wards across:
  - Budget tiers: Micro (₹0.05 Cr – ₹1.5 Cr), Moderate (₹1.5 Cr – ₹5.0 Cr), and Capital (₹5.0 Cr – ₹30.0 Cr).
  - Allocation strategies: Cool-Roof Focused, Urban Forestry Focused, Transit & Shading Focused, Water & Micro-Mist Focused, and Balanced Portfolio.
- **Model Ground Truth**:
  - `simulated_LST_C` and `cooling_effect_c` are computed directly by running UrbanLensAI's trained Random Forest model (`models/urbanlens_rf_deploy_model.pkl`).
  - Public health outcomes (`person_degrees_relieved`, `vulnerable_person_degrees_relieved`, `priority_weighted_relief_score`) and ROI metrics (`cooling_efficiency_c_per_cr`, `cost_per_person_degree_inr`, `roi_rating`) are pre-computed for every row.
