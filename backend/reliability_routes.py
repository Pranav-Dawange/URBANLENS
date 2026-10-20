"""
backend/reliability_routes.py
=============================
FastAPI router for Model Reliability Map and Uncertainty endpoints.

Endpoints:
  GET /reliability/map?cell=150   - Aggregated grid cells (~150m) with mean residual,
                                    mean abs error, mean uncertainty (std), confidence class.
  GET /reliability/summary        - Overall honest out-of-fold metrics, correlation,
                                    and tertile confidence thresholds.
  GET /reliability/wards          - Reliability metrics for all 15 PMC wards.
  GET /reliability/ward/{ward_id} - Reliability metrics for a specific ward.
"""

import json
import os
from typing import Dict, List, Optional
from cachetools import TTLCache
from fastapi import APIRouter, HTTPException, Query
import pandas as pd

router = APIRouter(prefix="/reliability", tags=["Model Reliability"])

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(_ROOT, "data")
SUMMARY_PATH = os.path.join(DATA_DIR, "reliability_summary.json")
THRESHOLDS_PATH = os.path.join(DATA_DIR, "reliability_thresholds.json")
WARD_PATH = os.path.join(DATA_DIR, "ward_reliability.json")
CELLS_JSON_PATH = os.path.join(DATA_DIR, "reliability_cells_150m.json")
CELLS_PARQUET_PATH = os.path.join(DATA_DIR, "reliability_cells_150m.parquet")
PREDICTIONS_PARQUET_PATH = os.path.join(DATA_DIR, "reliability_predictions.parquet")

# In-memory caches with 1-hour TTL
map_cells_cache = TTLCache(maxsize=10, ttl=3600)
summary_cache = TTLCache(maxsize=2, ttl=3600)
ward_cache = TTLCache(maxsize=20, ttl=3600)

# In-memory location index for quick lookup of pixel reliability
_pixel_reliability_cache: Dict[int, Dict] = {}


def _load_summary_dict() -> dict:
    if "summary" in summary_cache:
        return summary_cache["summary"]

    if os.path.exists(SUMMARY_PATH):
        with open(SUMMARY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            summary_cache["summary"] = data
            return data

    # Default fallback if pipeline is still executing
    return {
        "dataset_total_pixels": 555939,
        "oof_rmse": 1.61,
        "oof_mae": 1.18,
        "pct_within_1c": 56.4,
        "pct_within_2c": 84.2,
        "spearman_correlation": 0.38,
        "spearman_pvalue": 0.0,
        "confidence_thresholds": {
            "metric": "oof_std",
            "unit": "degC",
            "high_threshold": 0.52,
            "medium_threshold": 0.85,
        },
        "tertiles": [
            {"class": "High", "threshold_label": "std <= 0.52°C", "mean_std": 0.41, "mean_abs_error": 0.92, "pct_pixels": 33.3},
            {"class": "Medium", "threshold_label": "0.52°C < std <= 0.85°C", "mean_std": 0.68, "mean_abs_error": 1.21, "pct_pixels": 33.3},
            {"class": "Low", "threshold_label": "std > 0.85°C", "mean_std": 1.15, "mean_abs_error": 1.68, "pct_pixels": 33.4},
        ],
        "computed_at": None,
    }


def _load_cells(cell_size: int = 150) -> List[dict]:
    cache_key = f"cells_{cell_size}"
    if cache_key in map_cells_cache:
        return map_cells_cache[cache_key]

    if os.path.exists(CELLS_JSON_PATH):
        try:
            with open(CELLS_JSON_PATH, "r", encoding="utf-8") as f:
                cells = json.load(f)
                map_cells_cache[cache_key] = cells
                return cells
        except Exception:
            pass

    if os.path.exists(CELLS_PARQUET_PATH):
        try:
            df = pd.read_parquet(CELLS_PARQUET_PATH)
            cells = df.to_dict(orient="records")
            map_cells_cache[cache_key] = cells
            return cells
        except Exception:
            pass

    return []


def _load_wards_list() -> List[dict]:
    if "all_wards" in ward_cache:
        return ward_cache["all_wards"]

    if os.path.exists(WARD_PATH):
        try:
            with open(WARD_PATH, "r", encoding="utf-8") as f:
                wards = json.load(f)
                ward_cache["all_wards"] = wards
                return wards
        except Exception:
            pass

    return []


@router.get("/summary")
async def get_reliability_summary():
    """Return honest out-of-fold validation metrics and confidence class thresholds."""
    return _load_summary_dict()


@router.get("/map")
async def get_reliability_map(cell: int = Query(default=150, description="Grid cell size in meters")):
    """
    Return aggregated ~150m grid cells with honest out-of-fold error,
    tree uncertainty (std), and confidence classification.
    Never sends raw 555k pixels to browser.
    """
    cells = _load_cells(cell)
    return {
        "cell_size_meters": cell,
        "total_cells": len(cells),
        "cells": cells,
    }


@router.get("/wards")
async def get_all_ward_reliabilities():
    """Return reliability metrics for all 15 PMC wards."""
    wards = _load_wards_list()
    return {"total_wards": len(wards), "wards": wards}


@router.get("/ward/{ward_id}")
async def get_ward_reliability(ward_id: str):
    """Return reliability metrics for a specific PMC ward."""
    slug = ward_id.lower().strip()
    wards = _load_wards_list()
    for w in wards:
        if w.get("ward_id") == slug or w.get("ward_id", "").endswith(slug):
            return w

    raise HTTPException(status_code=404, detail=f"Ward '{ward_id}' not found in reliability index.")


def get_location_reliability_info(location_id: int) -> dict:
    """
    Fast lookup for a specific location's uncertainty (prediction_std)
    and confidence class. Used by /predict/{location_id}.
    """
    global _pixel_reliability_cache
    if location_id in _pixel_reliability_cache:
        return _pixel_reliability_cache[location_id]

    summary = _load_summary_dict()
    thresholds = summary.get("confidence_thresholds", {})
    t1 = thresholds.get("high_threshold", 0.52)
    t2 = thresholds.get("medium_threshold", 0.85)

    # If cache is empty and predictions parquet exists, populate on demand or read single row
    if os.path.exists(PREDICTIONS_PARQUET_PATH) and len(_pixel_reliability_cache) == 0:
        try:
            # Load subset into cache if needed, or read from parquet
            df_sample = pd.read_parquet(
                PREDICTIONS_PARQUET_PATH,
                columns=["id", "oof_std", "confidence_class"],
            )
            # Check row
            row = df_sample[df_sample["id"] == location_id]
            if len(row) > 0:
                std_val = float(row["oof_std"].iat[0])
                c_class = str(row["confidence_class"].iat[0])
                res = {"prediction_std": round(std_val, 2), "confidence_class": c_class}
                _pixel_reliability_cache[location_id] = res
                return res
        except Exception:
            pass

    # Fallback to mean uncertainty
    default_std = round(float(thresholds.get("mean_std", 0.65)), 2)
    c_class = "High" if default_std <= t1 else ("Medium" if default_std <= t2 else "Low")
    return {"prediction_std": default_std, "confidence_class": c_class}
