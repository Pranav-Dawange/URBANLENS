"""
UrbanLens AI: Ward-Level Budget Allocator & Thermal Cooling Optimizer
====================================================================
Decision-support module coupling authoritative Random Forest LST predictions
and environmental heat-vulnerability priority rankings with a constrained
priority-weighted municipal capital budget allocator across Pune's 15 wards.

Methodology:
- Authoritative Ward Heat-Vulnerability Priority:
    Derived from UrbanLensAI's Random Forest Regressor (models/urbanlens_rf_deploy_model.pkl)
    aggregated over all 30m pixels in each PMC administrative ward:
        priority_score = 0.40 * norm(mean_predicted_lst)
                       + 0.35 * norm(1 - mean_ndvi)
                       + 0.25 * norm(mean_population)
- Allocation Policy:
    Under standard policy ('equity'), funding strictly follows priority rank
    (Rank 1 Kasba-Vishrambaugwada >= Rank 2 Bhavani Peth >= ... >= Rank 15 Ghole Road),
    subject to physical intervention capacity ceilings and the total municipal budget.
- Empirical Cooling Sensitivities:
    Computed via UrbanLensAI's supported Random Forest simulation pipeline
    (models/simulation_module.py) per intervention unit in each ward.
"""
from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

# Project Root directory
ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT_DIR / "data" / "ward_budget_allocator_dataset.json"

INTERVENTIONS = ["urban_forestry", "cool_roofs", "cool_pavements", "water_mist", "green_transit"]

KEY_MAP = {
    "water_mist_systems": "water_mist",
    "green_transit_shelters": "green_transit",
    "urban_forestry": "urban_forestry",
    "cool_roofs": "cool_roofs",
    "cool_pavements": "cool_pavements",
}
REV_KEY_MAP = {v: k for k, v in KEY_MAP.items()}

# Unit economics (Rs crore per unit) benchmarked to Pune Climate Action Plan (PCAP)
UNIT_COST_CR = {
    "urban_forestry": 0.15,    # per hectare
    "cool_roofs": 0.12,        # per 10,000 m2 of roof
    "cool_pavements": 0.28,    # per road km
    "water_mist": 0.085,       # per node
    "green_transit": 0.045,    # per shelter
}

UNIT_LABEL = {
    "urban_forestry": "units_ha",
    "cool_roofs": "units_10k_sqm",
    "cool_pavements": "units_km",
    "water_mist": "units_nodes",
    "green_transit": "units_shelters",
}

DISCRETE = {"water_mist", "green_transit"}   # discrete physical units

MODES = {
    "equity": "Priority-score weighted allocation (standard policy: higher rank receives higher funds)",
    "vulnerable": "Vulnerable population heat relief prioritization",
    "utilitarian": "Total population thermal relief maximization (person-degrees)",
    "cooling": "Maximum physical thermal cooling (area-weighted surface temperature reduction)",
}


@lru_cache(maxsize=1)
def load_dataset() -> dict[str, Any]:
    """Load authoritative ward statistics and RF-derived cooling sensitivities."""
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Authoritative dataset not found at: {DATA_PATH}")
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    # Ensure wards are strictly sorted by priority rank (Rank 1 first)
    data["wards"] = sorted(data["wards"], key=lambda w: w["priority_rank"])
    return data


def solve(
    total_budget_cr: float,
    mode: str = "equity",
    equity_floor_pct: float = 0.0,
    top_k: int = 5,
    ward_ids: list[str] | None = None,
    intervention_weights: dict[str, float] | None = None,
    max_share_pct: float | None = None,
) -> dict[str, Any]:
    """
    Allocate budget across wards and interventions according to Random Forest
    heat-vulnerability prioritization and unit cooling sensitivities.
    """
    if total_budget_cr <= 0:
        raise ValueError("total_budget_cr must be > 0")

    dataset = load_dataset()
    all_wards = dataset["wards"]

    # Filter included wards
    if ward_ids and ward_ids != ["all"]:
        allowed_wards = [w for w in all_wards if w["ward_id"] in ward_ids]
        if not allowed_wards:
            raise ValueError(f"No matching wards in: {ward_ids}")
    else:
        allowed_wards = list(all_wards)

    # Filter active interventions
    weights = intervention_weights or {k: 1.0 for k in INTERVENTIONS}
    active_invs = [k for k in INTERVENTIONS if weights.get(k, 1.0) > 0]
    if not active_invs:
        raise ValueError("At least one intervention must have weight > 0")

    # Portfolio balance ceiling
    max_share = (max_share_pct / 100.0) if (max_share_pct is not None and max_share_pct > 0) else None

    # Compute physical budget capacity per ward across active interventions
    ward_caps = {}
    for w in allowed_wards:
        cap = 0.0
        for ik in active_invs:
            json_key = REV_KEY_MAP.get(ik, ik)
            inv_data = w["interventions"].get(json_key, {})
            cap += float(inv_data.get("max_cost_cr", 0.0))
        ward_caps[w["ward_id"]] = cap

    # Compute strategy weights per ward
    raw_weights = {}
    for w in allowed_wards:
        wid = w["ward_id"]
        p_score = float(w["priority_score"])
        tot_pop = float(w["estimated_population"])
        vul_pop = float(w["vulnerable_population"])
        area_ha = float(w["area_hectares"])
        mean_lst = float(w["mean_predicted_lst"])

        if mode == "equity":
            # Standard policy: weight directly by RF priority score
            raw_weights[wid] = p_score
        elif mode == "vulnerable":
            # Focus on vulnerable residents in thermal stress areas
            raw_weights[wid] = vul_pop * p_score
        elif mode == "utilitarian":
            # Citizen headcount thermal relief
            raw_weights[wid] = tot_pop * p_score
        elif mode == "cooling":
            # Maximum physical cooling: thermal excess above comfort threshold x area
            raw_weights[wid] = max(0.1, mean_lst - 35.0) * (area_ha / 100.0)
        else:
            raise ValueError(f"Unknown mode: {mode}. Must be one of {list(MODES.keys())}")

    # Standard policy monotonicity guarantee:
    # Under 'equity' mode, weights must strictly decrease with rank
    if mode == "equity":
        sorted_by_rank = sorted(allowed_wards, key=lambda x: x["priority_rank"])
        prev_w = float("inf")
        for sw in sorted_by_rank:
            wid = sw["ward_id"]
            curr_w = raw_weights[wid]
            if curr_w >= prev_w:
                curr_w = prev_w * 0.99
            raw_weights[wid] = curr_w
            prev_w = curr_w

    ward_allocations_cr = {w["ward_id"]: 0.0 for w in allowed_wards}
    budget_to_allocate = total_budget_cr

    # Step 1: Priority protection / Equity floor
    if equity_floor_pct > 0 and top_k > 0:
        floor_budget = total_budget_cr * (equity_floor_pct / 100.0)
        top_wards = [w for w in allowed_wards if w["priority_rank"] <= top_k]
        if top_wards:
            top_w_sum = sum(raw_weights[w["ward_id"]] for w in top_wards)
            if top_w_sum > 0:
                for tw in top_wards:
                    wid = tw["ward_id"]
                    target = floor_budget * (raw_weights[wid] / top_w_sum)
                    allotted = min(target, ward_caps[wid])
                    ward_allocations_cr[wid] += allotted
                    budget_to_allocate -= allotted

    # Step 2: Main allocation water-filling across available ward capacities
    for _ in range(25):
        if budget_to_allocate <= 1e-4:
            break

        available_wards = [
            w for w in allowed_wards
            if ward_allocations_cr[w["ward_id"]] < ward_caps[w["ward_id"]] - 1e-4
        ]
        if not available_wards:
            break

        w_sum = sum(raw_weights[w["ward_id"]] for w in available_wards)
        if w_sum <= 0:
            break

        allocated_this_round = 0.0
        for aw in available_wards:
            wid = aw["ward_id"]
            share = raw_weights[wid] / w_sum
            target_add = budget_to_allocate * share
            remaining_cap = ward_caps[wid] - ward_allocations_cr[wid]
            add_amount = min(target_add, remaining_cap)
            ward_allocations_cr[wid] += add_amount
            allocated_this_round += add_amount

        budget_to_allocate -= allocated_this_round
        if allocated_this_round <= 1e-4:
            break

    # Monotonicity adjustment for standard policy ('equity') without floor:
    # Ensure Rank 1 >= Rank 2 >= ... >= Rank 15 unless constrained by ward physical cap
    if mode == "equity" and equity_floor_pct <= 0:
        sorted_allowed = sorted(allowed_wards, key=lambda x: x["priority_rank"])
        for idx in range(len(sorted_allowed) - 1):
            w_high = sorted_allowed[idx]["ward_id"]
            w_low = sorted_allowed[idx + 1]["ward_id"]
            if (
                ward_allocations_cr[w_high] < ward_allocations_cr[w_low]
                and ward_allocations_cr[w_high] < ward_caps[w_high]
            ):
                diff = (ward_allocations_cr[w_low] - ward_allocations_cr[w_high]) / 2.0 + 0.01
                transfer = min(
                    diff,
                    ward_caps[w_high] - ward_allocations_cr[w_high],
                    ward_allocations_cr[w_low],
                )
                ward_allocations_cr[w_high] += transfer
                ward_allocations_cr[w_low] -= transfer

    # Step 3: Distribute each ward's allocated budget across active interventions
    results_wards = []
    total_allocated_cr = 0.0
    global_intervention_spent = {k: 0.0 for k in INTERVENTIONS}

    for w in allowed_wards:
        wid = w["ward_id"]
        w_budget = ward_allocations_cr[wid]
        if w_budget <= 0.001:
            continue

        inv_candidates = []
        for ik in active_invs:
            json_key = REV_KEY_MAP.get(ik, ik)
            inv_data = w["interventions"].get(json_key, {})
            c_per_cr = float(inv_data.get("cooling_per_crore_c", 0.0))
            max_c = float(inv_data.get("max_cost_cr", 0.0))
            u_cost = UNIT_COST_CR[ik]
            inv_candidates.append({
                "key": ik,
                "json_key": json_key,
                "c_per_cr": c_per_cr,
                "user_weight": weights.get(ik, 1.0),
                "score": c_per_cr * weights.get(ik, 1.0),
                "max_cost_cr": max_c,
                "unit_cost_cr": u_cost,
                "is_discrete": ik in DISCRETE,
            })

        # Sort interventions by empirical cooling efficiency
        inv_candidates.sort(key=lambda x: -x["score"])

        w_remaining = w_budget
        w_investments = {}
        w_cooling = 0.0

        for cand in inv_candidates:
            if w_remaining <= 1e-4:
                break
            ik = cand["key"]
            cap_limit = cand["max_cost_cr"]
            if max_share is not None:
                glob_left = (max_share * total_budget_cr) - global_intervention_spent[ik]
                cap_limit = min(cap_limit, max(0.0, glob_left))

            spend = min(w_remaining, cap_limit)
            if cand["is_discrete"]:
                units = math.floor(spend / cand["unit_cost_cr"] + 1e-9)
                spend = units * cand["unit_cost_cr"]

            if spend > 0:
                w_investments[ik] = spend
                w_remaining -= spend
                global_intervention_spent[ik] += spend
                w_cooling += spend * cand["c_per_cr"]

        # Re-allocate any surplus from discrete floor rounding into continuous interventions
        if w_remaining > 1e-3:
            for cand in inv_candidates:
                if not cand["is_discrete"] and w_remaining > 1e-3:
                    ik = cand["key"]
                    cap_limit = cand["max_cost_cr"] - w_investments.get(ik, 0.0)
                    if max_share is not None:
                        glob_left = (max_share * total_budget_cr) - global_intervention_spent[ik]
                        cap_limit = min(cap_limit, max(0.0, glob_left))
                    extra = min(w_remaining, max(0.0, cap_limit))
                    if extra > 0:
                        w_investments[ik] = w_investments.get(ik, 0.0) + extra
                        w_remaining -= extra
                        global_intervention_spent[ik] += extra
                        w_cooling += extra * cand["c_per_cr"]

        actual_w_spend = sum(w_investments.values())
        if actual_w_spend <= 1e-3:
            continue

        total_allocated_cr += actual_w_spend

        # Format investments structure matching frontend expectations
        formatted_invs = {}
        for ik, cost in w_investments.items():
            if cost > 0:
                u_lbl = UNIT_LABEL[ik]
                raw_units = cost / UNIT_COST_CR[ik]
                units_val = int(round(raw_units)) if ik in DISCRETE else round(raw_units, 2)
                formatted_invs[ik] = {
                    u_lbl: units_val,
                    "cost_cr": round(cost, 3),
                }

        base_lst = float(w["mean_predicted_lst"])
        tot_pop = int(w["estimated_population"])
        vul_pop = int(w["vulnerable_population"])
        cooling_achieved = round(w_cooling, 2)

        results_wards.append({
            "ward_id": w["ward_id"],
            "ward_name": w["ward_name"],
            "priority_rank": int(w["priority_rank"]),
            "allocated_budget_cr": round(actual_w_spend, 3),
            "cooling_achieved_c": cooling_achieved,
            "baseline_lst_c": round(base_lst, 2),
            "post_intervention_lst_c": round(base_lst - cooling_achieved, 2),
            "person_degrees_relieved": int(cooling_achieved * tot_pop),
            "vulnerable_person_degrees_relieved": int(cooling_achieved * vul_pop),
            "investments": formatted_invs,
        })

    # Sort results by allocated budget descending
    results_wards.sort(key=lambda r: -r["allocated_budget_cr"])

    # Compute city-wide aggregate statistics
    tot_pdeg = sum(r["person_degrees_relieved"] for r in results_wards)
    tot_vpdeg = sum(r["vulnerable_person_degrees_relieved"] for r in results_wards)
    tot_area_ha = sum(float(w["area_hectares"]) for w in allowed_wards)
    area_map = {w["ward_id"]: float(w["area_hectares"]) for w in allowed_wards}

    city_cooling = (
        sum(r["cooling_achieved_c"] * area_map.get(r["ward_id"], 0.0) for r in results_wards)
        / tot_area_ha
        if tot_area_ha
        else 0.0
    )

    top_k_spend = sum(r["allocated_budget_cr"] for r in results_wards if r["priority_rank"] <= top_k)
    share_top_k = round(100.0 * top_k_spend / total_allocated_cr, 1) if total_allocated_cr > 0 else 0.0

    summary = {
        "optimization_mode": mode,
        "objective": MODES[mode],
        "total_budget_requested_cr": round(total_budget_cr, 3),
        "total_budget_allocated_cr": round(total_allocated_cr, 3),
        "unallocated_cr": round(total_budget_cr - total_allocated_cr, 3),
        "wards_funded": len(results_wards),
        "city_average_cooling_c": round(city_cooling, 2),
        "total_person_degrees_relieved": tot_pdeg,
        "vulnerable_person_degrees_relieved": tot_vpdeg,
        "cost_per_person_degree_inr": round((total_allocated_cr * 1e7) / tot_pdeg, 2) if tot_pdeg > 0 else None,
        "share_to_top_priority_wards_pct": share_top_k,
        "equity_floor_pct": equity_floor_pct,
        "top_funded_ward": results_wards[0]["ward_name"] if results_wards else None,
        "intervention_mix_cr": {k: round(v, 3) for k, v in global_intervention_spent.items()},
    }

    return {
        "summary": summary,
        "ward_allocations": results_wards,
        "model": {
            "type": "Random Forest Regressor (UrbanLensAI LST Model)",
            "reference": "models/urbanlens_rf_deploy_model.pkl",
            "disclaimer": "This is a model-based projection, not a guaranteed real-world outcome.",
        },
    }


def catalog() -> dict[str, Any]:
    """Catalog endpoint for the frontend providing wards, caps, and unit costs."""
    dataset = load_dataset()
    wards = dataset["wards"]

    interventions_catalog = [
        {"key": k, "unit": UNIT_LABEL[k], "unit_cost_cr": UNIT_COST_CR[k]}
        for k in INTERVENTIONS
    ]

    ward_entries = []
    total_caps = 0.0
    for w in wards:
        caps_dict = {}
        for ik in INTERVENTIONS:
            json_key = REV_KEY_MAP.get(ik, ik)
            inv_data = w["interventions"].get(json_key, {})
            c_val = float(inv_data.get("max_cost_cr", 0.0))
            caps_dict[ik] = c_val
            total_caps += c_val

        ward_entries.append({
            "ward_id": w["ward_id"],
            "ward_name": w["ward_name"],
            "priority_rank": int(w["priority_rank"]),
            "priority_score": float(w["priority_score"]),
            "total_population": int(w["estimated_population"]),
            "vulnerable_population": int(w["vulnerable_population"]),
            "area_ha": float(w["area_hectares"]),
            "baseline_lst_c": round(float(w["mean_predicted_lst"]), 2),
            "caps_cr": caps_dict,
        })

    return {
        "interventions": interventions_catalog,
        "modes": MODES,
        "wards": ward_entries,
        "max_useful_budget_cr": round(total_caps, 2),
    }


def init():
    """Warmup dataset at startup."""
    load_dataset()
