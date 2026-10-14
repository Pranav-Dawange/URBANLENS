"""
UrbanLens AI: Ward-level budget optimizer.

Loads the XGBoost cooling model trained in Colab and finds the split of a budget
across 15 PMC wards x 5 interventions that maximises the chosen objective.

Files expected in MODEL_DIR (default: <repo>/models):
    budget_cooling_xgb.json        trained XGBoost model
    budget_cooling_xgb_meta.json   feature order, best iteration, ward profiles, metrics
    ward_caps_cr.json              max Rs crore per ward x intervention (data + physical limits)

Method: greedy marginal-benefit search. Each round tries every
(ward, intervention, step size) and buys the move with the best objective gain
per rupee. Several step sizes let it get past flat starts in the response curves.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import xgboost as xgb

MODEL_DIR = Path(os.getenv("URBANLENS_MODEL_DIR", Path(__file__).resolve().parents[1] / "models"))

INTERVENTIONS = ["urban_forestry", "cool_roofs", "cool_pavements", "water_mist", "green_transit"]

# Unit economics (Rs crore per unit), matching the training dataset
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
DISCRETE = {"water_mist", "green_transit"}   # whole units only

MODES = {
    "equity": "cooling x population x priority score",
    "vulnerable": "cooling x vulnerable population",
    "utilitarian": "cooling x population (person-degrees)",
    "cooling": "area-weighted city cooling",
}


@dataclass
class Engine:
    booster: xgb.Booster
    iteration_range: tuple[int, int]
    features: list[str]
    budget_cols: list[int]          # column positions of the 5 budget features
    ward_ids: list[str]
    ward_names: list[str]
    ward_X: np.ndarray              # (15, n_features) with budget columns = 0
    info: dict[str, np.ndarray]     # per-ward arrays: population, area, ...
    caps: np.ndarray                # (15, 5) Rs crore
    meta: dict


@lru_cache(maxsize=1)
def load_engine(model_dir: str | None = None) -> Engine:
    d = Path(model_dir) if model_dir else MODEL_DIR
    meta = json.loads((d / "budget_cooling_xgb_meta.json").read_text())
    caps_raw = json.loads((d / "ward_caps_cr.json").read_text())

    booster = xgb.Booster()
    booster.load_model(str(d / "budget_cooling_xgb.json"))

    features = meta["features"]
    budget_feats = meta["budget_features"]
    assert [b.replace("budget_", "").replace("_cr", "") for b in budget_feats] == INTERVENTIONS, \
        "budget feature order in meta does not match INTERVENTIONS"

    wards = sorted(meta["wards"], key=lambda w: -w["priority_score"])   # rank 1 first
    ward_X = np.zeros((len(wards), len(features)))
    for i, w in enumerate(wards):
        for j, f in enumerate(features):
            ward_X[i, j] = w.get(f, 0.0) if f not in budget_feats else 0.0

    caps = np.zeros((len(wards), len(INTERVENTIONS)))
    for i, w in enumerate(wards):
        row = caps_raw.get(w["ward_name"]) or caps_raw.get(w["ward_id"]) or {}
        for j, b in enumerate(budget_feats):
            caps[i, j] = float(row.get(b, row.get(INTERVENTIONS[j], 0.0)) or 0.0)

    info = {k: np.array([float(w[k]) for w in wards]) for k in
            ["priority_score", "total_population", "vulnerable_population",
             "ward_area_hectares", "baseline_LST_C"]}
    info["priority_rank"] = np.arange(1, len(wards) + 1)

    return Engine(
        booster=booster,
        iteration_range=(0, int(meta["best_iteration"]) + 1),
        features=features,
        budget_cols=[features.index(b) for b in budget_feats],
        ward_ids=[w["ward_id"] for w in wards],
        ward_names=[w["ward_name"] for w in wards],
        ward_X=ward_X,
        info=info,
        caps=caps,
        meta=meta,
    )


def _predict(eng: Engine, ward_idx: np.ndarray, alloc_rows: np.ndarray) -> np.ndarray:
    """Predicted cooling (deg C) for each ward index with its row of 5 budgets."""
    X = eng.ward_X[ward_idx].copy()
    X[:, eng.budget_cols] = alloc_rows
    dm = xgb.DMatrix(X, feature_names=eng.features)
    return np.clip(eng.booster.predict(dm, iteration_range=eng.iteration_range), 0, None)


def _weights(eng: Engine, mode: str) -> np.ndarray:
    i = eng.info
    if mode == "equity":
        return i["total_population"] * i["priority_score"]
    if mode == "vulnerable":
        return i["vulnerable_population"]
    if mode == "utilitarian":
        return i["total_population"]
    if mode == "cooling":
        return i["ward_area_hectares"] / i["ward_area_hectares"].sum()
    raise ValueError(f"mode must be one of {list(MODES)}")


def _greedy(eng, alloc, current, budget, allowed, cap, w, pref, step, jumps, max_share, total):
    """Spend up to `budget` on wards in `allowed`. Mutates alloc/current. Returns money spent."""
    nw, ni = alloc.shape
    wi, ii, ki = (a.ravel() for a in np.meshgrid(np.arange(nw), np.arange(ni), np.array(jumps), indexing="ij"))
    amount = ki * step
    k = np.arange(len(wi))
    usable = allowed[wi] & (pref[ii] > 0)
    spent = 0.0
    while budget - spent >= step - 1e-9:
        trial = alloc[wi].copy()
        trial[k, ii] += amount
        ok = usable & (spent + amount <= budget + 1e-9) & (trial[k, ii] <= cap[wi, ii] + 1e-9)
        if max_share is not None:
            ok &= alloc[:, ii].sum(axis=0) + amount <= max_share * total + 1e-9
        if not ok.any():
            break
        idx = np.flatnonzero(ok)
        pred = _predict(eng, wi[idx], trial[idx])
        gain = (pred - current[wi[idx]]) * w[wi[idx]] * pref[ii[idx]] / amount[idx]
        b = int(np.argmax(gain))
        if gain[b] <= 0:
            break
        c = idx[b]
        alloc[wi[c]] = trial[c]
        current[wi[c]] = pred[b]
        spent += amount[c]
    return spent


def _fill_leftover(eng, alloc, current, total, allowed, w, pref, max_share):
    unit = np.array([UNIT_COST_CR[k] for k in INTERVENTIONS])
    nw, ni = alloc.shape
    wi, ii = (a.ravel() for a in np.meshgrid(np.arange(nw), np.arange(ni), indexing="ij"))
    usable = allowed[wi] & (pref[ii] > 0)
    while True:
        left = total - alloc.sum()
        trial = alloc[wi].copy()
        trial[np.arange(len(wi)), ii] += unit[ii]
        ok = usable & (unit[ii] <= left + 1e-9) & (trial[np.arange(len(wi)), ii] <= eng.caps[wi, ii] + 1e-9)
        if max_share is not None:
            ok &= alloc[:, ii].sum(axis=0) + unit[ii] <= max_share * total + 1e-9
        if not ok.any():
            return
        idx = np.flatnonzero(ok)
        pred = _predict(eng, wi[idx], trial[idx])
        gain = (pred - current[wi[idx]]) * w[wi[idx]] * pref[ii[idx]] / unit[ii[idx]]
        b = int(np.argmax(gain))
        if gain[b] <= 0:
            return
        c = idx[b]
        alloc[wi[c]] = trial[c]
        current[wi[c]] = pred[b]


def solve(
    total_budget_cr: float,
    mode: str = "equity",
    equity_floor_pct: float = 0.0,
    top_k: int = 5,
    ward_ids: list[str] | None = None,
    intervention_weights: dict[str, float] | None = None,
    max_share_pct: float | None = None,
    step_cr: float = 0.25,
) -> dict:
    eng = load_engine()
    nw, ni = len(eng.ward_ids), len(INTERVENTIONS)
    w = _weights(eng, mode)

    allowed = np.ones(nw, dtype=bool)
    if ward_ids and ward_ids != ["all"]:
        unknown = set(ward_ids) - set(eng.ward_ids)
        if unknown:
            raise ValueError(f"unknown ward_ids: {sorted(unknown)}")
        allowed = np.array([wid in ward_ids for wid in eng.ward_ids])

    pref = np.array([float((intervention_weights or {}).get(k, 1.0)) for k in INTERVENTIONS])
    if (pref < 0).any():
        raise ValueError("intervention_weights must be >= 0 (0 excludes an intervention)")
    max_share = None if max_share_pct is None else max_share_pct / 100.0
    jumps = (1, 2, 4, 8)

    alloc = np.zeros((nw, ni))
    base = _predict(eng, np.arange(nw), alloc)          # model's value at zero spend
    current = base.copy()

    spent = 0.0
    if equity_floor_pct > 0:
        top = allowed & (eng.info["priority_rank"] <= top_k)
        spent += _greedy(eng, alloc, current, total_budget_cr * equity_floor_pct / 100,
                         top, eng.caps, w, pref, step_cr, jumps, max_share, total_budget_cr)
    spent += _greedy(eng, alloc, current, total_budget_cr - spent,
                     allowed, eng.caps, w, pref, step_cr, jumps, max_share, total_budget_cr)

    # Whole units for misting nodes and shelters: round down, then re-predict
    for j, k in enumerate(INTERVENTIONS):
        if k in DISCRETE:
            alloc[:, j] = np.floor(alloc[:, j] / UNIT_COST_CR[k] + 1e-9) * UNIT_COST_CR[k]
    # Spend what rounding left over, one whole unit at a time
    current = _predict(eng, np.arange(nw), alloc)
    _fill_leftover(eng, alloc, current, total_budget_cr, allowed, w, pref, max_share)
    final = _predict(eng, np.arange(nw), alloc)
    cooling = np.where(alloc.sum(axis=1) > 0, final - base, 0.0)
    cooling = np.clip(cooling, 0, None)

    return _format(eng, alloc, cooling, total_budget_cr, mode, equity_floor_pct, top_k)


def _format(eng, alloc, cooling, requested, mode, floor_pct, top_k) -> dict:
    i = eng.info
    rows = []
    for r in np.argsort(-alloc.sum(axis=1)):
        total = float(alloc[r].sum())
        if total <= 0:
            continue
        inv = {}
        for j, k in enumerate(INTERVENTIONS):
            if alloc[r, j] > 0:
                units = alloc[r, j] / UNIT_COST_CR[k]
                inv[k] = {UNIT_LABEL[k]: int(round(units)) if k in DISCRETE else round(units, 2),
                          "cost_cr": round(float(alloc[r, j]), 3)}
        c = float(cooling[r])
        rows.append({
            "ward_id": eng.ward_ids[r],
            "ward_name": eng.ward_names[r],
            "priority_rank": int(i["priority_rank"][r]),
            "allocated_budget_cr": round(total, 3),
            "cooling_achieved_c": round(c, 2),
            "baseline_lst_c": round(float(i["baseline_LST_C"][r]), 2),
            "post_intervention_lst_c": round(float(i["baseline_LST_C"][r]) - c, 2),
            "person_degrees_relieved": int(c * i["total_population"][r]),
            "vulnerable_person_degrees_relieved": int(c * i["vulnerable_population"][r]),
            "investments": inv,
        })

    allocated = float(alloc.sum())
    pdeg = sum(r["person_degrees_relieved"] for r in rows)
    top_mask = i["priority_rank"] <= top_k
    mix = {k: round(float(alloc[:, j].sum()), 3) for j, k in enumerate(INTERVENTIONS)}
    return {
        "summary": {
            "optimization_mode": mode,
            "objective": MODES[mode],
            "total_budget_requested_cr": round(requested, 3),
            "total_budget_allocated_cr": round(allocated, 3),
            "unallocated_cr": round(requested - allocated, 3),
            "wards_funded": len(rows),
            "city_average_cooling_c": round(float((cooling * i["ward_area_hectares"]).sum()
                                                  / i["ward_area_hectares"].sum()), 3),
            "total_person_degrees_relieved": int(pdeg),
            "vulnerable_person_degrees_relieved": int(sum(r["vulnerable_person_degrees_relieved"] for r in rows)),
            "cost_per_person_degree_inr": round(allocated * 1e7 / pdeg, 2) if pdeg else None,
            "share_to_top_priority_wards_pct": round(100 * float(alloc[top_mask].sum()) / allocated, 1) if allocated else 0.0,
            "equity_floor_pct": floor_pct,
            "top_funded_ward": rows[0]["ward_name"] if rows else None,
            "intervention_mix_cr": mix,
        },
        "ward_allocations": rows,
        "model": {
            "type": "XGBoost regressor (surrogate of the UrbanLens cooling simulation)",
            "test_mae_c": eng.meta.get("test_metrics", {}).get("mae"),
            "test_r2": eng.meta.get("test_metrics", {}).get("r2"),
        },
    }


def catalog() -> dict:
    """Wards, caps and unit costs for the frontend."""
    eng = load_engine()
    return {
        "interventions": [{"key": k, "unit": UNIT_LABEL[k], "unit_cost_cr": UNIT_COST_CR[k]} for k in INTERVENTIONS],
        "modes": MODES,
        "wards": [{
            "ward_id": eng.ward_ids[r],
            "ward_name": eng.ward_names[r],
            "priority_rank": int(eng.info["priority_rank"][r]),
            "priority_score": float(eng.info["priority_score"][r]),
            "total_population": int(eng.info["total_population"][r]),
            "vulnerable_population": int(eng.info["vulnerable_population"][r]),
            "area_ha": float(eng.info["ward_area_hectares"][r]),
            "baseline_lst_c": round(float(eng.info["baseline_LST_C"][r]), 2),
            "caps_cr": {k: float(eng.caps[r, j]) for j, k in enumerate(INTERVENTIONS)},
        } for r in range(len(eng.ward_ids))],
        "max_useful_budget_cr": round(float(eng.caps.sum()), 2),
    }
