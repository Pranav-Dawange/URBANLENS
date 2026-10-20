"""
test_reliability_suite.py
=========================
Comprehensive automated test suite for the Model Reliability Map feature.
Tests Supabase records, backend endpoints, mathematical monotonicity,
additive field integrity, and spatial cross-validation metrics.

Run with:
    pytest test_reliability_suite.py -v
"""

import json
import os
import pytest
from fastapi.testclient import TestClient
from backend.main import app
from database.db_utils import _supabase

client = TestClient(app)

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")


# ==============================================================================
# 1. Supabase Database Integration Tests
# ==============================================================================

class TestSupabaseReliabilityData:
    def test_reliability_table_exists_and_has_all_pixels(self):
        """Verify the Supabase reliability table contains all 555,939 rows."""
        resp = _supabase.table("reliability").select("location_id", count="exact").limit(1).execute()
        assert resp.count == 555939, f"Expected 555,939 rows in reliability, found {resp.count}"

    def test_reliability_table_schema_and_values(self):
        """Verify reliability table columns and plausible numeric values."""
        sample = _supabase.table("reliability").select("location_id, oof_pred, oof_residual, oof_std, confidence_class").limit(5).execute().data
        assert len(sample) == 5
        for row in sample:
            assert isinstance(row["location_id"], int)
            assert isinstance(row["oof_pred"], (int, float))
            assert 20.0 <= row["oof_pred"] <= 55.0, "Predicted LST outside plausible range"
            assert isinstance(row["oof_residual"], (int, float))
            assert isinstance(row["oof_std"], (int, float))
            assert row["oof_std"] >= 0.0, "Tree uncertainty (std) cannot be negative"
            assert row["confidence_class"] in {"High", "Medium", "Low"}

    def test_ward_summary_reliability_columns(self):
        """Verify all 15 PMC wards have populated reliability metrics in Supabase."""
        wards = _supabase.table("ward_summary").select("ward_id, mean_abs_error, mean_uncertainty, reliability_class").execute().data
        assert len(wards) == 15, f"Expected 15 wards, found {len(wards)}"
        for w in wards:
            assert w["mean_abs_error"] is not None, f"Ward {w['ward_id']} missing mean_abs_error"
            assert w["mean_uncertainty"] is not None, f"Ward {w['ward_id']} missing mean_uncertainty"
            assert w["reliability_class"] in {"High", "Medium", "Low"}, f"Invalid reliability_class for {w['ward_id']}"
            assert 0.4 <= w["mean_abs_error"] <= 3.0, f"MAE out of expected bounds for {w['ward_id']}"
            assert 0.2 <= w["mean_uncertainty"] <= 2.5, f"Uncertainty out of expected bounds for {w['ward_id']}"


# ==============================================================================
# 2. Backend Reliability API Endpoints
# ==============================================================================

class TestReliabilityEndpoints:
    def test_get_reliability_summary(self):
        """Test GET /reliability/summary endpoint metrics and specification conformance."""
        resp = client.get("/reliability/summary")
        assert resp.status_code == 200
        data = resp.json()

        assert data["dataset_total_pixels"] == 555939
        assert 1.4 <= data["oof_rmse"] <= 1.7, f"OOF RMSE {data['oof_rmse']} not in 1.4–1.7°C range"
        assert 0.8 <= data["oof_mae"] <= 1.5
        assert data["pct_within_1c"] > 40.0
        assert data["pct_within_2c"] > 75.0
        assert data["spearman_correlation"] > 0.0, "Spearman correlation between std and error must be positive"

    def test_tertile_monotonic_progression(self):
        """Verify that typical error strictly increases from High to Low confidence tertiles."""
        resp = client.get("/reliability/summary")
        assert resp.status_code == 200
        tertiles = resp.json()["tertiles"]
        assert len(tertiles) == 3

        high = next(t for t in tertiles if t["class"] == "High")
        med = next(t for t in tertiles if t["class"] == "Medium")
        low = next(t for t in tertiles if t["class"] == "Low")

        # Monotonic verification: High MAE < Med MAE < Low MAE
        assert high["mean_abs_error"] < med["mean_abs_error"], "Medium error should be higher than High confidence error"
        assert med["mean_abs_error"] < low["mean_abs_error"], "Low error should be higher than Medium confidence error"
        assert high["mean_std"] < med["mean_std"] < low["mean_std"], "Mean uncertainty must increase across tertiles"

    def test_get_reliability_map_cells(self):
        """Test GET /reliability/map?cell=150 returns aggregated cells without blowing up payload."""
        resp = client.get("/reliability/map?cell=150")
        assert resp.status_code == 200
        data = resp.json()

        assert "cells" in data
        assert "total_cells" in data
        assert data["total_cells"] > 1000, "Expected thousands of aggregated ~150m grid cells"
        assert data["total_cells"] < 50000, "Aggregated cells must be well under 555k to ensure responsive Leaflet rendering"

        sample_cell = data["cells"][0]
        required_keys = {"cell_lat", "cell_lon", "mean_residual", "mean_abs_error", "mean_std", "confidence_class", "pixel_count"}
        assert required_keys.issubset(sample_cell.keys())
        assert sample_cell["confidence_class"] in {"High", "Medium", "Low"}
        assert sample_cell["pixel_count"] >= 1

    def test_get_reliability_wards_list(self):
        """Test GET /reliability/wards returns all 15 wards."""
        resp = client.get("/reliability/wards")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_wards"] == 15
        assert len(data["wards"]) == 15

    def test_get_single_ward_reliability(self):
        """Test GET /reliability/ward/{ward_id} for valid and invalid wards."""
        # Valid ward
        resp = client.get("/reliability/ward/admin-ward-01-aundh")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ward_id"] == "admin-ward-01-aundh"
        assert "mean_abs_error" in data
        assert "mean_uncertainty" in data
        assert data["reliability_class"] in {"High", "Medium", "Low"}

        # Invalid ward
        resp_404 = client.get("/reliability/ward/non-existent-ward-xyz")
        assert resp_404.status_code == 404


# ==============================================================================
# 3. Additive Integration & Backward Compatibility Tests
# ==============================================================================

class TestBackwardCompatibilityAndExtensions:
    def test_predict_endpoint_additive_fields(self):
        """Verify /predict/{id} includes prediction_std and confidence_class while preserving existing fields."""
        loc_id = 20000
        resp = client.get(f"/predict/{loc_id}")
        assert resp.status_code == 200
        data = resp.json()

        # Existing fields MUST be preserved
        assert "location_id" in data
        assert "predicted_lst" in data
        assert "model_version" in data
        assert "from_cache" in data

        # Additive fields MUST be present
        assert "prediction_std" in data, "prediction_std missing from /predict response"
        assert isinstance(data["prediction_std"], (int, float))
        assert "confidence_class" in data, "confidence_class missing from /predict response"
        assert data["confidence_class"] in {"High", "Medium", "Low"}

    def test_simulate_endpoint_includes_change_std(self):
        """Verify /simulate reports change_std_C without altering baseline/simulated cards separately."""
        payload = {
            "location_id": 20000,
            "changes": {"NDVI": 0.20, "NDBI": -0.10}
        }
        resp = client.post("/simulate", json=payload)
        assert resp.status_code == 200
        data = resp.json()

        # Existing fields
        assert "baseline_LST_C" in data
        assert "simulated_LST_C" in data
        assert "change_C" in data
        assert "changes" in data

        # Additive uncertainty on the change
        assert "change_std_C" in data, "change_std_C missing from /simulate response"
        assert isinstance(data["change_std_C"], (int, float))
        assert data["change_std_C"] >= 0.0

        # Math consistency: change_C equals simulated - baseline
        expected_change = round(data["simulated_LST_C"] - data["baseline_LST_C"], 2)
        assert abs(data["change_C"] - expected_change) <= 0.02
