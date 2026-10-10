"""
database/generate_15k_budget_simulation_dataset.py
==================================================
Generates a comprehensive 15,000-row synthetic dataset for training Machine Learning
and Optimization models for the Ward-Level Budget Allocator Simulator.

Dataset Size:
  - 15,000 scenarios (1,000 diverse budget allocation scenarios across all 15 PMC wards)
  - Features: Ward demographics, environmental baselines, budget allocation decisions,
    physical quantities deployed, satellite deltas, and model-derived ground-truth
    cooling relief (°C), population impact, and ROI metrics.

Ground Truth Generation:
  - Ground truth surface temperatures (simulated_LST_C) are evaluated directly through
    UrbanLensAI's deployed Random Forest model (models/urbanlens_rf_deploy_model.pkl).

Outputs:
  - data/ward_budget_allocator_dataset_15k.csv (15,000 rows, 42 columns)
"""

import os
import sys
import time
import json
import numpy as np
import pandas as pd

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import database.db_utils as dbu

# Unit costs in ₹ Crores (based on PMC standards)
UNIT_COSTS_CR = {
    "urban_forestry": 0.15,       # ₹15 Lakhs per hectare
    "cool_roofs": 0.12,           # ₹12 Lakhs per 10,000 m² (₹120/m²)
    "cool_pavements": 0.28,       # ₹28 Lakhs per street km
    "water_mist_systems": 0.085,  # ₹8.5 Lakhs per node
    "green_transit_shelters": 0.045, # ₹4.5 Lakhs per shelter
}

# Environmental deltas generated per 1 unit of physical intervention
FEATURE_DELTAS_PER_UNIT = {
    "urban_forestry": {
        "NDVI": 0.0075,
        "Built_minus_Green": -0.0075,
        "NDVI_nbhd16_mean": 0.0060,
        "NDVI_wnbhd_mean": 0.0035,
    },
    "cool_roofs": {
        "NDBI": -0.0090,
        "Built_minus_Green": -0.0090,
        "NDBI_nbhd16_mean": -0.0075,
        "NDBI_wnbhd_mean": -0.0040,
    },
    "cool_pavements": {
        "NDBI": -0.0045,
        "Built_minus_Green": -0.0045,
        "NDBI_nbhd16_mean": -0.0035,
        "NDBI_wnbhd_mean": -0.0020,
    },
    "water_mist_systems": {
        "NDWI": 0.0040,
        "NDWI_nbhd16_mean": 0.0035,
        "NDWI_wnbhd_mean": 0.0020,
    },
    "green_transit_shelters": {
        "NDVI": 0.0020,
        "Built_minus_Green": -0.0020,
        "NDVI_nbhd16_mean": 0.0015,
    }
}


def generate_15k_dataset(scenarios_per_ward: int = 1000):
    t0 = time.time()
    print("=" * 70)
    print("UrbanLensAI: Generating 15,000-Row Budget Allocation ML Training Dataset")
    print("=" * 70)

    # 1. Load Wards & Model
    print("\n[Step 1/5] Fetching 15 PMC wards from database...")
    wards = dbu.get_all_wards()
    if not wards:
        raise RuntimeError("No wards found. Check database connection.")
    print(f"Loaded {len(wards)} wards.")

    print("\n[Step 2/5] Loading Random Forest model and feature column definitions...")
    model, feature_cols = dbu._get_model()
    print(f"Loaded RF model with {len(feature_cols)} input features.")

    # Load 15-ward capacity metadata from the catalog if available
    catalog_path = os.path.join(ROOT_DIR, "data", "ward_budget_allocator_dataset.json")
    with open(catalog_path, "r", encoding="utf-8") as f:
        catalog_data = json.load(f)

    ward_meta_lookup = {w["ward_id"]: w for w in catalog_data["wards"]}

    rows = []
    feature_matrix = []

    np.random.seed(42)  # For reproducible sampling

    print(f"\n[Step 3/5] Simulating {scenarios_per_ward} allocation scenarios per ward ({len(wards) * scenarios_per_ward:,} total)...")

    scenario_counter = 1

    for ward in sorted(wards, key=lambda x: x["priority_score"], reverse=True):
        ward_id = ward["ward_id"]
        ward_name = ward["ward_name"]
        pixel_count = ward["pixel_count"]
        area_km2 = round((pixel_count * 900) / 1e6, 2)
        area_ha = round(area_km2 * 100, 1)

        est_population = int(ward["mean_population"] * pixel_count)
        pop_density = int(est_population / area_km2) if area_km2 > 0 else 0
        vulnerable_pop = int(est_population * (0.28 if pop_density > 20000 else 0.20))

        base_lst = round(float(ward["mean_predicted_lst"]), 2)
        base_ndvi = round(float(ward["mean_ndvi"]), 4)
        base_ndbi = round(float(ward["mean_ndbi"]), 4)
        priority_score = round(float(ward["priority_score"]), 4)
        priority_rank = int(ward_meta_lookup[ward_id]["priority_rank"])

        c_lon = ward.get("centroid_lon") or 73.8567
        c_lat = ward.get("centroid_lat") or 18.5204

        # Baseline feature vector for this ward
        loc = dbu.get_nearest_location(c_lon, c_lat)
        base_row_df = dbu._build_feature_row(loc)
        base_row = base_row_df.iloc[0].to_dict()
        base_pred_lst = float(model.predict(base_row_df)[0])

        # Max capacities for this ward
        w_meta = ward_meta_lookup[ward_id]["interventions"]
        max_caps = {
            "urban_forestry": w_meta["urban_forestry"]["max_capacity"],
            "cool_roofs": w_meta["cool_roofs"]["max_capacity"],
            "cool_pavements": w_meta["cool_pavements"]["max_capacity"],
            "water_mist_systems": w_meta["water_mist_systems"]["max_capacity"],
            "green_transit_shelters": w_meta["green_transit_shelters"]["max_capacity"],
        }
        max_total_budget_cr = ward_meta_lookup[ward_id]["total_max_budget_capacity_cr"]

        # Generate 1,000 scenarios for this ward
        for i in range(scenarios_per_ward):
            # Budget distribution tiers:
            # 30% small budgets (₹0.05 - ₹1.5 Cr)
            # 45% moderate budgets (₹1.5 - ₹5.0 Cr)
            # 25% major budgets (₹5.0 - max_capacity Cr)
            tier_rand = np.random.rand()
            if tier_rand < 0.30:
                total_budget = round(np.random.uniform(0.05, 1.50), 3)
            elif tier_rand < 0.75:
                total_budget = round(np.random.uniform(1.50, 5.00), 3)
            else:
                total_budget = round(np.random.uniform(5.00, max(5.5, max_total_budget_cr)), 3)

            # Allocation strategies:
            strat_rand = np.random.rand()
            if strat_rand < 0.25:
                strategy = "Cool-Roof Focused"
                weights = np.random.dirichlet([1.0, 5.0, 1.0, 1.0, 1.0])
            elif strat_rand < 0.45:
                strategy = "Urban Forestry Focused"
                weights = np.random.dirichlet([5.0, 1.0, 1.0, 1.0, 1.0])
            elif strat_rand < 0.65:
                strategy = "Transit & Shading Focused"
                weights = np.random.dirichlet([1.0, 1.5, 3.5, 1.5, 3.5])
            elif strat_rand < 0.80:
                strategy = "Water & Micro-Mist Focused"
                weights = np.random.dirichlet([1.0, 1.0, 1.0, 4.5, 1.5])
            else:
                strategy = "Balanced Portfolio"
                weights = np.random.dirichlet([2.0, 2.0, 2.0, 2.0, 2.0])

            # Split budget across interventions
            b_forestry = round(total_budget * weights[0], 3)
            b_cool_roofs = round(total_budget * weights[1], 3)
            b_cool_pave = round(total_budget * weights[2], 3)
            b_water_mist = round(total_budget * weights[3], 3)
            b_transit = round(total_budget * weights[4], 3)

            # Calculate physical units
            u_forestry = round(b_forestry / UNIT_COSTS_CR["urban_forestry"], 2)
            u_cool_roofs = round(b_cool_roofs / UNIT_COSTS_CR["cool_roofs"], 2)  # 10k sqm units
            u_cool_pave = round(b_cool_pave / UNIT_COSTS_CR["cool_pavements"], 2)
            u_water_mist = int(round(b_water_mist / UNIT_COSTS_CR["water_mist_systems"]))
            u_transit = int(round(b_transit / UNIT_COSTS_CR["green_transit_shelters"]))

            # Capacity utilization and saturation
            cap_util_forestry = round((u_forestry / max_caps["urban_forestry"]) * 100, 1)
            cap_util_roofs = round((u_cool_roofs / max_caps["cool_roofs"]) * 100, 1)
            cap_util_pave = round((u_cool_pave / max_caps["cool_pavements"]) * 100, 1)

            # Cap effective deployment at physical maximum (saturation)
            eff_u_forestry = min(u_forestry, max_caps["urban_forestry"])
            eff_u_roofs = min(u_cool_roofs, max_caps["cool_roofs"])
            eff_u_pave = min(u_cool_pave, max_caps["cool_pavements"])
            eff_u_mist = min(u_water_mist, max_caps["water_mist_systems"])
            eff_u_transit = min(u_transit, max_caps["green_transit_shelters"])

            is_within_capacity = (
                u_forestry <= max_caps["urban_forestry"] and
                u_cool_roofs <= max_caps["cool_roofs"] and
                u_cool_pave <= max_caps["cool_pavements"] and
                u_water_mist <= max_caps["water_mist_systems"] and
                u_transit <= max_caps["green_transit_shelters"]
            )

            # Calculate environmental deltas based on effective units
            d_ndvi = (
                eff_u_forestry * FEATURE_DELTAS_PER_UNIT["urban_forestry"]["NDVI"] +
                eff_u_transit * FEATURE_DELTAS_PER_UNIT["green_transit_shelters"]["NDVI"]
            )
            d_ndbi = (
                eff_u_roofs * FEATURE_DELTAS_PER_UNIT["cool_roofs"]["NDBI"] +
                eff_u_pave * FEATURE_DELTAS_PER_UNIT["cool_pavements"]["NDBI"]
            )
            d_ndwi = (
                eff_u_mist * FEATURE_DELTAS_PER_UNIT["water_mist_systems"]["NDWI"]
            )
            d_b_minus_g = (
                eff_u_forestry * FEATURE_DELTAS_PER_UNIT["urban_forestry"]["Built_minus_Green"] +
                eff_u_roofs * FEATURE_DELTAS_PER_UNIT["cool_roofs"]["Built_minus_Green"] +
                eff_u_pave * FEATURE_DELTAS_PER_UNIT["cool_pavements"]["Built_minus_Green"] +
                eff_u_transit * FEATURE_DELTAS_PER_UNIT["green_transit_shelters"]["Built_minus_Green"]
            )

            d_ndvi_nbhd = (
                eff_u_forestry * FEATURE_DELTAS_PER_UNIT["urban_forestry"]["NDVI_nbhd16_mean"] +
                eff_u_transit * FEATURE_DELTAS_PER_UNIT["green_transit_shelters"]["NDVI_nbhd16_mean"]
            )
            d_ndbi_nbhd = (
                eff_u_roofs * FEATURE_DELTAS_PER_UNIT["cool_roofs"]["NDBI_nbhd16_mean"] +
                eff_u_pave * FEATURE_DELTAS_PER_UNIT["cool_pavements"]["NDBI_nbhd16_mean"]
            )
            d_ndwi_nbhd = (
                eff_u_mist * FEATURE_DELTAS_PER_UNIT["water_mist_systems"]["NDWI_nbhd16_mean"]
            )

            # Construct simulated feature row for Random Forest model
            sim_feature_row = dict(base_row)
            sim_feature_row["NDVI"] = float(np.clip(sim_feature_row.get("NDVI", 0.0) + d_ndvi, -1.0, 1.0))
            sim_feature_row["NDBI"] = float(np.clip(sim_feature_row.get("NDBI", 0.0) + d_ndbi, -1.0, 1.0))
            sim_feature_row["NDWI"] = float(np.clip(sim_feature_row.get("NDWI", 0.0) + d_ndwi, -1.0, 1.0))
            sim_feature_row["Built_minus_Green"] = float(sim_feature_row.get("Built_minus_Green", 0.0) + d_b_minus_g)
            sim_feature_row["NDVI_nbhd16_mean"] = float(np.clip(sim_feature_row.get("NDVI_nbhd16_mean", 0.0) + d_ndvi_nbhd, -1.0, 1.0))
            sim_feature_row["NDBI_nbhd16_mean"] = float(np.clip(sim_feature_row.get("NDBI_nbhd16_mean", 0.0) + d_ndbi_nbhd, -1.0, 1.0))
            sim_feature_row["NDWI_nbhd16_mean"] = float(np.clip(sim_feature_row.get("NDWI_nbhd16_mean", 0.0) + d_ndwi_nbhd, -1.0, 1.0))

            # Store for batch vectorized inference
            feature_matrix.append([sim_feature_row[col] for col in feature_cols])

            # Metadata and scenario record
            scenario_meta = {
                "scenario_id": f"SCEN_{scenario_counter:05d}",
                "ward_id": ward_id,
                "ward_name": ward_name,
                "priority_rank": priority_rank,
                "priority_score": priority_score,
                "ward_area_km2": area_km2,
                "ward_area_hectares": area_ha,
                "total_population": est_population,
                "population_density_per_km2": pop_density,
                "vulnerable_population": vulnerable_pop,
                "centroid_lon": c_lon,
                "centroid_lat": c_lat,
                "baseline_LST_C": base_pred_lst,
                "baseline_NDVI": base_ndvi,
                "baseline_NDBI": base_ndbi,
                "total_budget_cr": total_budget,
                "budget_urban_forestry_cr": b_forestry,
                "budget_cool_roofs_cr": b_cool_roofs,
                "budget_cool_pavements_cr": b_cool_pave,
                "budget_water_mist_cr": b_water_mist,
                "budget_green_transit_cr": b_transit,
                "units_urban_forestry_ha": u_forestry,
                "units_cool_roofs_10k_sqm": u_cool_roofs,
                "units_cool_pavements_km": u_cool_pave,
                "units_water_mist_nodes": u_water_mist,
                "units_green_transit_shelters": u_transit,
                "capacity_utilization_forestry_pct": cap_util_forestry,
                "capacity_utilization_roofs_pct": cap_util_roofs,
                "capacity_utilization_pave_pct": cap_util_pave,
                "is_within_physical_capacity": is_within_capacity,
                "delta_NDVI": round(d_ndvi, 5),
                "delta_NDBI": round(d_ndbi, 5),
                "delta_NDWI": round(d_ndwi, 5),
                "delta_Built_minus_Green": round(d_b_minus_g, 5),
                "investment_strategy": strategy,
            }

            rows.append(scenario_meta)
            scenario_counter += 1

    # -----------------------------------------------------------------------------
    # 4. Vectorized Model Evaluation
    # -----------------------------------------------------------------------------
    print(f"\n[Step 4/5] Evaluating Random Forest predictions across all {len(feature_matrix):,} scenarios...")
    X_arr = np.array(feature_matrix)
    t_pred0 = time.time()
    predicted_lsts = model.predict(X_arr)
    print(f"Batch prediction complete in {time.time() - t_pred0:.3f} seconds.")

    # -----------------------------------------------------------------------------
    # 5. Compute Impact, Population Degrees, and ROI Metrics
    # -----------------------------------------------------------------------------
    print("\n[Step 5/5] Calculating cooling delta, public health impact, and ROI metrics...")
    for idx, r in enumerate(rows):
        sim_lst = round(float(predicted_lsts[idx]), 2)
        base_lst = r["baseline_LST_C"]
        cooling_c = round(max(0.0, base_lst - sim_lst), 2)  # Inverted so cooling is positive
        total_budget = r["total_budget_cr"]
        cooling_per_cr = round(cooling_c / total_budget, 3) if total_budget > 0 else 0.0

        pop = r["total_population"]
        vuln_pop = r["vulnerable_population"]
        pri_score = r["priority_score"]

        person_degrees = int(cooling_c * pop)
        vuln_person_degrees = int(cooling_c * vuln_pop)
        pri_weighted_score = round((cooling_c * pop * pri_score) / 1e4, 2)

        cost_per_person_deg = round((total_budget * 1e7) / max(1, person_degrees), 2)

        # ROI Categorization
        if cooling_per_cr >= 0.35 and r["is_within_physical_capacity"]:
            roi_cat = "Exceptional"
        elif cooling_per_cr >= 0.20:
            roi_cat = "High"
        elif cooling_per_cr >= 0.08:
            roi_cat = "Moderate"
        else:
            roi_cat = "Suboptimal"

        r["simulated_LST_C"] = sim_lst
        r["cooling_effect_c"] = cooling_c
        r["cooling_efficiency_c_per_cr"] = cooling_per_cr
        r["person_degrees_relieved"] = person_degrees
        r["vulnerable_person_degrees_relieved"] = vuln_person_degrees
        r["priority_weighted_relief_score"] = pri_weighted_score
        r["cost_per_person_degree_inr"] = cost_per_person_deg
        r["roi_rating"] = roi_cat

    # Convert to DataFrame
    df = pd.DataFrame(rows)

    # Save to CSV
    csv_out_path = os.path.join(ROOT_DIR, "data", "ward_budget_allocator_dataset_15k.csv")
    df.to_csv(csv_out_path, index=False)
    file_size_mb = os.path.getsize(csv_out_path) / (1024 * 1024)

    print("\n" + "=" * 70)
    print(f"SUCCESS! Created 15,000-Row Dataset: {csv_out_path}")
    print(f"Shape: {df.shape[0]:,} rows × {df.shape[1]} columns")
    print(f"File Size: {file_size_mb:.2f} MB")
    print(f"Total Execution Time: {time.time() - t0:.2f} seconds")
    print("=" * 70)

    return df


if __name__ == "__main__":
    generate_15k_dataset(scenarios_per_ward=1000)
