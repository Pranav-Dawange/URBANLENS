"""
database/generate_budget_allocator_dataset.py
=============================================
Generates a calibrated synthetic dataset for the Ward-Level Budget Allocator Simulator
and Civil Cooling Investment Optimization Framework.

The dataset integrates:
  1. The 15 real PMC administrative wards from Supabase / data/pune-admin-wards.geojson.
  2. The project's deployed Random Forest model (models/urbanlens_rf_deploy_model.pkl)
     to evaluate real model-based cooling sensitivities for each ward.
  3. Realistic civil engineering unit costs and intervention constraints for Indian municipal
     planning (PMC Climate Action Plan & Heat Action Plan benchmarks).
  4. Physical capacities per ward (available land for trees, roof area, street length, transit hubs).

Outputs:
  - data/ward_budget_allocator_dataset.json
  - data/ward_budget_allocator_dataset.csv
"""

import os
import sys
import json
import math
import numpy as np
import pandas as pd

# Ensure project root is in path
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import database.db_utils as dbu
import models.simulation_module as sim

# -----------------------------------------------------------------------------
# 1. INTERVENTION DEFINITIONS & UNIT ECONOMICS (PMC / Indian Municipal Standards)
# -----------------------------------------------------------------------------
INTERVENTIONS_CATALOG = {
    "urban_forestry": {
        "id": "urban_forestry",
        "name": "Urban Afforestation & Miyawaki Pockets",
        "description": "Dense native tree clusters, avenue plantation and park micro-forests.",
        "unit": "hectares",
        "unit_cost_cr": 0.15,          # ₹15 Lakhs per hectare
        "unit_cost_lakhs": 15.0,
        "gestation_years": 2.5,
        "primary_feature": "NDVI",
        "co_benefits": ["Air Quality (+AQI)", "Biodiversity", "Stormwater Drainage"],
        "delta_features_per_unit": {
            "NDVI": 0.0075,
            "Built_minus_Green": -0.0075,
            "NDVI_nbhd16_mean": 0.0060,
            "NDVI_wnbhd_mean": 0.0035,
        }
    },
    "cool_roofs": {
        "id": "cool_roofs",
        "name": "Cool Roofs & Solar Reflective Coating",
        "description": "High-albedo reflective coating (SRI > 80) on public and residential buildings.",
        "unit": "10k_sqm",             # 10,000 m² (1 hectare of roof)
        "unit_cost_cr": 0.12,          # ₹12 Lakhs per 10,000 m² (₹120/m²)
        "unit_cost_lakhs": 12.0,
        "gestation_years": 0.1,        # Immediate (<1 month)
        "primary_feature": "NDBI",
        "co_benefits": ["Indoor Thermal Relief", "Reduced AC Energy Demand", "Rapid Deployment"],
        "delta_features_per_unit": {
            "NDBI": -0.0090,
            "Built_minus_Green": -0.0090,
            "NDBI_nbhd16_mean": -0.0075,
            "NDBI_wnbhd_mean": -0.0040,
        }
    },
    "cool_pavements": {
        "id": "cool_pavements",
        "name": "Permeable & Cool Pavements",
        "description": "Reflective permeable paving and shaded pedestrian corridors along main roads.",
        "unit": "km_street",           # Kilometres of roadway / walkway
        "unit_cost_cr": 0.28,          # ₹28 Lakhs per km
        "unit_cost_lakhs": 28.0,
        "gestation_years": 0.5,
        "primary_feature": "NDBI",
        "co_benefits": ["Groundwater Recharge", "Pedestrian Thermal Comfort", "Reduced Puddle Accumulation"],
        "delta_features_per_unit": {
            "NDBI": -0.0045,
            "Built_minus_Green": -0.0045,
            "NDBI_nbhd16_mean": -0.0035,
            "NDBI_wnbhd_mean": -0.0020,
        }
    },
    "water_mist_systems": {
        "id": "water_mist_systems",
        "name": "Urban Retention Ponds & Misting Hubs",
        "description": "Micro-mist cooling pavilions, fountain nodes, and restored nullah wetlands.",
        "unit": "nodes",               # Individual installation site
        "unit_cost_cr": 0.085,         # ₹8.5 Lakhs per node
        "unit_cost_lakhs": 8.5,
        "gestation_years": 0.3,
        "primary_feature": "NDWI",
        "co_benefits": ["Evaporative Cooling", "Outdoor Gathering Relief", "Urban Aesthetic"],
        "delta_features_per_unit": {
            "NDWI": 0.0040,
            "NDWI_nbhd16_mean": 0.0035,
            "NDWI_wnbhd_mean": 0.0020,
        }
    },
    "green_transit_shelters": {
        "id": "green_transit_shelters",
        "name": "Green Transit Hubs & Living Shelters",
        "description": "Solar-shaded green-roof bus shelters and vertical living walls at transit stops.",
        "unit": "shelters",            # Individual shelter unit
        "unit_cost_cr": 0.045,         # ₹4.5 Lakhs per shelter
        "unit_cost_lakhs": 4.5,
        "gestation_years": 0.2,
        "primary_feature": "NDVI",
        "co_benefits": ["Commuter Heat Distress Relief", "Public Transit Adoption", "Micro-Shading"],
        "delta_features_per_unit": {
            "NDVI": 0.0020,
            "Built_minus_Green": -0.0020,
            "NDVI_nbhd16_mean": 0.0015,
        }
    }
}


def build_dataset():
    print("[1/5] Fetching 15 PMC wards from database...")
    wards = dbu.get_all_wards()
    if not wards:
        raise RuntimeError("No wards found in database. Ensure Supabase / ward_summary is populated.")
    print(f"Loaded {len(wards)} wards.")

    print("[2/5] Loading Random Forest model and explainer...")
    model, _ = dbu._get_model()
    explainer = dbu._get_explainer()

    dataset_records = []
    ward_profiles = {}

    print("[3/5] Calibrating physical capacity and running RF model simulations...")
    for w in sorted(wards, key=lambda x: x["priority_score"], reverse=True):
        ward_id = w["ward_id"]
        ward_name = w["ward_name"]
        pixel_count = w["pixel_count"]
        area_km2 = round((pixel_count * 900) / 1e6, 2)
        area_ha = round(area_km2 * 100, 1)

        # Population estimates
        est_population = int(w["mean_population"] * pixel_count)
        pop_density = int(est_population / area_km2) if area_km2 > 0 else 0
        vulnerable_pop = int(est_population * (0.28 if pop_density > 20000 else 0.20)) # children, elderly, slum density

        base_lst = round(float(w["mean_predicted_lst"]), 2)
        max_lst = round(float(w["max_predicted_lst"]), 2)
        base_ndvi = round(float(w["mean_ndvi"]), 4)
        base_ndbi = round(float(w["mean_ndbi"]), 4)
        priority_score = round(float(w["priority_score"]), 4)

        # Baseline feature vector from centroid location
        c_lon = w.get("centroid_lon") or 73.8567
        c_lat = w.get("centroid_lat") or 18.5204
        loc = dbu.get_nearest_location(c_lon, c_lat)
        feature_row = dbu._build_feature_row(loc)
        rf_baseline = float(model.predict(feature_row)[0])

        # Physical capacity calibration based on ward typology
        # e.g., dense inner city (Kasba, Bhavani Peth) has high roof area & transit, but limited open land for forestry
        is_dense_core = pop_density > 20000 or base_ndbi > 0.02
        is_large_peripheral = area_km2 > 20.0

        if is_dense_core:
            max_forestry_ha = round(max(3.0, area_ha * 0.03), 1)         # ~3% of land available for trees
            max_cool_roof_units = round(min(50.0, area_ha * 0.35), 1)    # 35% roof coverage (~500,000 m²)
            max_cool_pavement_km = round(min(18.0, area_km2 * 1.8), 1)
            max_water_mist_nodes = int(min(30, max(8, area_km2 * 3)))
            max_green_shelters = int(min(45, max(12, area_km2 * 4)))
        elif is_large_peripheral:
            max_forestry_ha = round(min(80.0, area_ha * 0.06), 1)        # ~6% of land available for trees
            max_cool_roof_units = round(min(30.0, area_ha * 0.12), 1)
            max_cool_pavement_km = round(min(35.0, area_km2 * 1.2), 1)
            max_water_mist_nodes = int(min(25, max(6, area_km2 * 0.8)))
            max_green_shelters = int(min(35, max(10, area_km2 * 1.2)))
        else:
            max_forestry_ha = round(min(35.0, area_ha * 0.045), 1)
            max_cool_roof_units = round(min(35.0, area_ha * 0.20), 1)
            max_cool_pavement_km = round(min(25.0, area_km2 * 1.4), 1)
            max_water_mist_nodes = int(min(20, max(5, area_km2 * 1.5)))
            max_green_shelters = int(min(30, max(8, area_km2 * 2.0)))

        capacities = {
            "urban_forestry": max_forestry_ha,
            "cool_roofs": max_cool_roof_units,
            "cool_pavements": max_cool_pavement_km,
            "water_mist_systems": max_water_mist_nodes,
            "green_transit_shelters": max_green_shelters,
        }

        # Calculate empirical cooling coefficients from Random Forest model for each intervention
        cooling_rates = {}
        for inv_key, inv_meta in INTERVENTIONS_CATALOG.items():
            delta_features = inv_meta["delta_features_per_unit"]
            # Test 5 units to get smooth gradient from the decision trees
            test_multiplier = 5.0
            test_changes = {k: v * test_multiplier for k, v in delta_features.items()}
            sim_res = sim.simulate_scenario(feature_row, test_changes, model)
            temp_drop_5x = -(sim_res["simulated_LST_C"] - sim_res["baseline_LST_C"])
            # Unit cooling in °C drop per 1 unit of intervention (floor at 0.015 to prevent tree step zero-drop)
            unit_cooling_c = round(max(0.015, temp_drop_5x / test_multiplier), 4)

            unit_cost_cr = inv_meta["unit_cost_cr"]
            # Cooling efficiency: °C drop per ₹1 Crore invested
            c_per_cr = round(unit_cooling_c / unit_cost_cr, 3)

            cooling_rates[inv_key] = {
                "unit_cooling_lst_c": unit_cooling_c,
                "cooling_per_crore_c": c_per_cr,
                "max_capacity": capacities[inv_key],
                "max_cost_cr": round(capacities[inv_key] * unit_cost_cr, 3),
                "max_cooling_c": round(capacities[inv_key] * unit_cooling_c, 3),
            }

        # Maximum possible cooling if all maximum capacities are funded
        total_max_cost_cr = round(sum(cooling_rates[k]["max_cost_cr"] for k in cooling_rates), 2)
        total_max_cooling_c = round(sum(cooling_rates[k]["max_cooling_c"] for k in cooling_rates), 2)

        ward_entry = {
            "ward_id": ward_id,
            "ward_name": ward_name,
            "priority_score": priority_score,
            "priority_rank": len(dataset_records) + 1,
            "mean_predicted_lst": base_lst,
            "max_predicted_lst": max_lst,
            "mean_ndvi": base_ndvi,
            "mean_ndbi": base_ndbi,
            "area_km2": area_km2,
            "area_hectares": area_ha,
            "estimated_population": est_population,
            "population_density_per_km2": pop_density,
            "vulnerable_population": vulnerable_pop,
            "centroid_lon": c_lon,
            "centroid_lat": c_lat,
            "total_max_budget_capacity_cr": total_max_cost_cr,
            "total_potential_cooling_c": total_max_cooling_c,
            "interventions": cooling_rates,
        }

        dataset_records.append(ward_entry)

    # -----------------------------------------------------------------------------
    # 4. EXPORT OUTPUTS
    # -----------------------------------------------------------------------------
    print("[4/5] Formatting and exporting datasets...")

    # A) JSON Dataset
    full_json_payload = {
        "metadata": {
            "title": "UrbanLensAI - Ward Level Civil Cooling Budget Allocation Dataset",
            "city": "Pune, Maharashtra, India",
            "authority": "Pune Municipal Corporation (PMC)",
            "total_wards": len(dataset_records),
            "generated_at": pd.Timestamp.now().isoformat(),
            "model_reference": "Random Forest Regressor (models/urbanlens_rf_deploy_model.pkl)",
            "data_sources": [
                "DataMeet Pune Wards GeoJSON (data/pune-admin-wards.geojson)",
                "Landsat-8 & Sentinel-2 Surface Temperature (LST)",
                "WorldPop Population Density 2026",
                "PMC Climate Action Plan & Heat Action Plan unit costing standards"
            ]
        },
        "interventions_catalog": INTERVENTIONS_CATALOG,
        "wards": dataset_records
    }

    json_path = os.path.join(ROOT_DIR, "data", "ward_budget_allocator_dataset.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(full_json_payload, f, indent=2)
    print(f"Exported JSON dataset: {json_path}")

    # B) Flattened CSV Dataset (Tabular)
    csv_rows = []
    for w in dataset_records:
        row = {
            "ward_id": w["ward_id"],
            "ward_name": w["ward_name"],
            "priority_rank": w["priority_rank"],
            "priority_score": w["priority_score"],
            "area_km2": w["area_km2"],
            "estimated_population": w["estimated_population"],
            "population_density_per_km2": w["population_density_per_km2"],
            "vulnerable_population": w["vulnerable_population"],
            "mean_predicted_lst": w["mean_predicted_lst"],
            "max_predicted_lst": w["max_predicted_lst"],
            "mean_ndvi": w["mean_ndvi"],
            "mean_ndbi": w["mean_ndbi"],
            "centroid_lon": w["centroid_lon"],
            "centroid_lat": w["centroid_lat"],
            "total_max_budget_cr": w["total_max_budget_capacity_cr"],
            "total_max_cooling_c": w["total_potential_cooling_c"],
        }
        # Flatten interventions
        for inv_key, inv_data in w["interventions"].items():
            row[f"{inv_key}_max_capacity"] = inv_data["max_capacity"]
            row[f"{inv_key}_max_cost_cr"] = inv_data["max_cost_cr"]
            row[f"{inv_key}_cooling_per_unit_c"] = inv_data["unit_cooling_lst_c"]
            row[f"{inv_key}_cooling_per_cr_c"] = inv_data["cooling_per_crore_c"]
            row[f"{inv_key}_max_cooling_c"] = inv_data["max_cooling_c"]
        csv_rows.append(row)

    df = pd.DataFrame(csv_rows)
    csv_path = os.path.join(ROOT_DIR, "data", "ward_budget_allocator_dataset.csv")
    df.to_csv(csv_path, index=False)
    print(f"Exported CSV dataset: {csv_path} ({len(df)} rows, {len(df.columns)} columns)")

    print("[5/5] Generation complete!")
    return full_json_payload, df


if __name__ == "__main__":
    build_dataset()
