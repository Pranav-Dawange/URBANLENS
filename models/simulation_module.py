"""
models/simulation_module.py
===========================
What-If thermal scenario simulation for UrbanLensAI.

Provides:
  - ``simulate_from_context``: primary shared-pipeline entrypoint that runs BOTH
    baseline and simulated inputs through the exact same ``feature_builder``
    (recomputing all dependent interactions such as ``Built_minus_Green`` and
    ``NDVI_NDBI_interact`` as well as the local ``k=16`` spatial neighbourhood
    statistics when ``affect_neighbours=True``).
  - ``simulate_scenario``: backward-compatible DataFrame entrypoint that also
    recomputes dependent interaction features and (optionally) neighbourhood means.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Mapping between model feature names and raw location dict keys
_RAW_LOC_KEY_MAP = {
    "NDVI":                 "ndvi",
    "NDBI":                 "ndbi",
    "NDWI":                 "ndwi",
    "Elevation":            "elevation",
    "Slope":                "slope",
    "Population_corrected": "population",
}

# Spectral indices bounded to [-1.0, 1.0]
_BOUNDED_INDICES = {"NDVI", "NDBI", "NDWI"}

# Neighbour tuple layout: (ndvi, ndbi, ndwi, population, lon, lat)
_NB_IDX_MAP = {
    "NDVI":                 0,
    "NDBI":                 1,
    "NDWI":                 2,
    "Population_corrected": 3,
}

# Explicit neighbourhood override keys per base variable
_NB_OVERRIDE_KEYS = {
    "NDVI":                 {"NDVI_nbhd16_mean", "NDVI_wnbhd_mean"},
    "NDBI":                 {"NDBI_nbhd16_mean", "NDBI_wnbhd_mean", "NDBI_nbhd16_std"},
    "NDWI":                 {"NDWI_nbhd16_mean", "NDWI_wnbhd_mean"},
    "Population_corrected": {"Population_nbhd16_mean"},
}


def _clamp_feature(feature: str, value: float) -> float:
    """Clamp physical indices to valid ranges."""
    if feature in _BOUNDED_INDICES:
        return float(np.clip(value, -1.0, 1.0))
    if feature == "Population_corrected":
        return max(0.0, float(value))
    return float(value)


def _evaluate_simulation(
    base_feature_row: pd.DataFrame,
    sim_feature_row: pd.DataFrame,
    changes: dict,
    model,
    explainer=None,
    affect_neighbours: bool = True,
) -> dict:
    """Run model prediction, per-tree disagreement, and optional SHAP attribution."""
    # Evaluate individual trees once in deterministic order so predictions and
    # tree-to-tree spread are bit-reproducible without parallel reduction jitter.
    tree_agreement_pct = None
    try:
        base_arr = base_feature_row.to_numpy()
        sim_arr = sim_feature_row.to_numpy()
        base_tree_preds = np.array(
            [float(tree.predict(base_arr)[0]) for tree in model.estimators_],
            dtype=np.float64,
        )
        sim_tree_preds = np.array(
            [float(tree.predict(sim_arr)[0]) for tree in model.estimators_],
            dtype=np.float64,
        )
        baseline_pred = float(base_tree_preds.mean())
        simulated_pred = float(sim_tree_preds.mean())
        delta = simulated_pred - baseline_pred
        tree_deltas = sim_tree_preds - base_tree_preds
        change_std = float(np.std(tree_deltas, ddof=0))
        if abs(delta) > 1e-9:
            same_sign = (tree_deltas < 0) if delta < 0 else (tree_deltas > 0)
            tree_agreement_pct = float(same_sign.mean() * 100.0)
        else:
            tree_agreement_pct = 0.0
    except Exception:
        baseline_pred = float(model.predict(base_feature_row)[0])
        simulated_pred = float(model.predict(sim_feature_row)[0])
        delta = simulated_pred - baseline_pred
        change_std = 0.15

    # Preserve full-precision floats internally; frontend rounds for display only.
    result = {
        "baseline_LST_C": baseline_pred,
        "simulated_LST_C": simulated_pred,
        "change_C": delta,
        "change_std_C": change_std,
        "tree_agreement_pct": tree_agreement_pct,
        "affect_neighbours": affect_neighbours,
        "changes": changes,
        "disclaimer": "This is a model-based projection, not a guaranteed real-world outcome.",
    }
    if explainer is not None:
        sv = explainer.shap_values(sim_feature_row)[0]
        contributions = pd.Series(sv, index=sim_feature_row.columns).sort_values(key=abs, ascending=False)
        result["top_contributors_after_change"] = [
            {"feature": feat, "contribution": round(float(val), 3)}
            for feat, val in contributions.head(5).items()
        ]
    return result


def simulate_from_context(
    base_loc: dict,
    neighbour_rows: list[tuple],
    dists: np.ndarray,
    feature_builder,
    changes: dict,
    model,
    explainer=None,
    affect_neighbours: bool = True,
) -> dict:
    """
    Simulate an intervention using the exact same ``feature_builder`` pipeline
    for both baseline and simulated feature vectors.

    Parameters
    ----------
    base_loc : dict
        Location dictionary from ``db_utils``.
    neighbour_rows : list[tuple]
        ``k=16`` nearest neighbours ``(ndvi, ndbi, ndwi, pop, lon, lat)``.
    dists : np.ndarray
        Haversine distances to each neighbour in radians.
    feature_builder : callable
        ``db_utils.build_feature_row(loc, neighbour_rows, dists)``.
    changes : dict
        Feature deltas to apply (e.g. ``{"NDVI": 0.10, "NDBI": -0.05}``).
    affect_neighbours : bool
        When True (default), applies deltas of changed spatial indices to the
        in-memory copy of non-water neighbouring cells in the local ``k=16``
        neighbourhood before rebuilding all neighbourhood & interaction features.
    """
    base_feature_row = feature_builder(base_loc, neighbour_rows, dists)

    for feature in changes:
        if feature not in base_feature_row.columns:
            raise ValueError(f"Feature '{feature}' not found in model's feature set")

    sim_loc = dict(base_loc)
    sim_neighbours = [list(r) for r in neighbour_rows]

    # 1. Apply raw location changes
    for feature, delta_value in changes.items():
        if feature in _RAW_LOC_KEY_MAP:
            loc_key = _RAW_LOC_KEY_MAP[feature]
            sim_loc[loc_key] = _clamp_feature(feature, float(sim_loc[loc_key]) + float(delta_value))

    # 2. Propagate local intervention to k=16 neighbouring cells (in-memory only)
    if affect_neighbours:
        for feature, delta_value in changes.items():
            if feature not in _NB_IDX_MAP:
                continue
            # Respect explicit neighbourhood override if caller supplied one (e.g. /chat)
            if _NB_OVERRIDE_KEYS[feature].intersection(changes.keys()):
                continue
            nb_idx = _NB_IDX_MAP[feature]
            for nb in sim_neighbours:
                # Preserve open water cells (NDWI > 0.1) when simulating land/tree/building edits
                if feature in {"NDVI", "NDBI"} and nb[2] > 0.1:
                    continue
                nb[nb_idx] = _clamp_feature(feature, float(nb[nb_idx]) + float(delta_value))

    sim_neighbours_tuples = [tuple(r) for r in sim_neighbours]

    # 3. Rebuild ALL 25 features through the exact same pipeline as baseline
    sim_feature_row = feature_builder(sim_loc, sim_neighbours_tuples, dists)

    # 4. Apply any remaining direct feature overrides (not raw loc features)
    for feature, delta_value in changes.items():
        if feature not in _RAW_LOC_KEY_MAP:
            sim_feature_row[feature] = _clamp_feature(
                feature, float(sim_feature_row[feature].iloc[0]) + float(delta_value)
            )

    return _evaluate_simulation(
        base_feature_row, sim_feature_row, changes, model, explainer, affect_neighbours
    )


def simulate_scenario(
    base_feature_row: pd.DataFrame,
    changes: dict,
    model,
    explainer=None,
    affect_neighbours: bool = True,
) -> dict:
    """
    Backward-compatible DataFrame simulation entrypoint.
    Applies deltas, propagates spatial index changes to neighbourhood means when
    ``affect_neighbours=True``, and recalculates dependent interaction terms.
    """
    simulated_row = base_feature_row.copy()

    for feature, delta_value in changes.items():
        if feature not in simulated_row.columns:
            raise ValueError(f"Feature '{feature}' not found in model's feature set")
        simulated_row[feature] = _clamp_feature(
            feature, float(simulated_row[feature].iloc[0]) + float(delta_value)
        )

    if affect_neighbours:
        for base_feat, nb_cols in (
            ("NDVI", ("NDVI_nbhd16_mean", "NDVI_wnbhd_mean")),
            ("NDBI", ("NDBI_nbhd16_mean", "NDBI_wnbhd_mean")),
            ("NDWI", ("NDWI_nbhd16_mean", "NDWI_wnbhd_mean")),
            ("Population_corrected", ("Population_nbhd16_mean",)),
        ):
            if base_feat in changes and not _NB_OVERRIDE_KEYS[base_feat].intersection(changes.keys()):
                delta_val = float(changes[base_feat])
                for col in nb_cols:
                    if col in simulated_row.columns:
                        simulated_row[col] = _clamp_feature(
                            base_feat, float(simulated_row[col].iloc[0]) + delta_val
                        )

    # Recalculate dependent interaction features whenever constituent features exist
    if {"NDVI", "NDBI", "NDVI_NDBI_interact"}.issubset(simulated_row.columns):
        simulated_row["NDVI_NDBI_interact"] = simulated_row["NDVI"] * simulated_row["NDBI"]
    if {"NDBI", "NDVI", "Built_minus_Green"}.issubset(simulated_row.columns):
        simulated_row["Built_minus_Green"] = simulated_row["NDBI"] - simulated_row["NDVI"]
    if {"Elevation", "Slope", "Elev_Slope_interact"}.issubset(simulated_row.columns):
        simulated_row["Elev_Slope_interact"] = simulated_row["Elevation"] * simulated_row["Slope"]

    return _evaluate_simulation(
        base_feature_row, simulated_row, changes, model, explainer, affect_neighbours
    )
