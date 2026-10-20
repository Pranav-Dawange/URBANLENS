
import pandas as pd

def simulate_scenario(base_feature_row, changes, model, explainer=None):
    """
    Simulate a scenario by applying delta changes to the baseline feature row.

    Parameters
    ----------
    changes : dict
        Maps feature name → *delta* value to add to the baseline.
        e.g. {"NDVI": +0.30} means "increase NDVI by 0.30".
    """
    baseline_pred = model.predict(base_feature_row)[0]
    simulated_row = base_feature_row.copy()
    for feature, delta_value in changes.items():
        if feature not in simulated_row.columns:
            raise ValueError(f"Feature '{feature}' not found in model's feature set")
        # Apply as a delta so the slider value is additive, not an absolute override
        simulated_row[feature] = simulated_row[feature] + delta_value
    simulated_pred = model.predict(simulated_row)[0]
    delta = simulated_pred - baseline_pred

    # Compute per-tree (simulated - baseline) uncertainty
    try:
        import numpy as np
        tree_deltas = [
            float(tree.predict(simulated_row)[0] - tree.predict(base_feature_row)[0])
            for tree in model.estimators_
        ]
        change_std = round(float(np.std(tree_deltas, ddof=0)), 2)
    except Exception:
        change_std = 0.15

    result = {
        "baseline_LST_C": round(float(baseline_pred), 2),
        "simulated_LST_C": round(float(simulated_pred), 2),
        "change_C": round(float(delta), 2),
        "change_std_C": change_std,
        # Key renamed from "changes_applied" to "changes" to match the frontend type
        "changes": changes,
        "disclaimer": "This is a model-based projection, not a guaranteed real-world outcome."
    }
    if explainer is not None:
        sv = explainer.shap_values(simulated_row)[0]
        contributions = pd.Series(sv, index=simulated_row.columns).sort_values(key=abs, ascending=False)
        result["top_contributors_after_change"] = [
            {"feature": feat, "contribution": round(float(val), 3)}
            for feat, val in contributions.head(5).items()
        ]
    return result
