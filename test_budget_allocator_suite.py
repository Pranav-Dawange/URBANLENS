"""
test_budget_allocator_suite.py
==============================
Comprehensive automated test suite for the UrbanLensAI Ward Budget Allocator feature.
Tests catalog, optimization engine, constraints, edge cases, and API error handling.
"""

import time
import pytest
from fastapi.testclient import TestClient

# Import the FastAPI application
from backend.main import app
import backend.budget_optimizer as bo

client = TestClient(app)


class TestBudgetCatalog:
    def test_catalog_endpoint(self):
        """Verify GET /api/budget-optimizer/catalog returns 15 wards and valid structure."""
        resp = client.get("/api/budget-optimizer/catalog")
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
        data = resp.json()

        # Interventions
        assert "interventions" in data
        assert len(data["interventions"]) == 5
        keys = [i["key"] for i in data["interventions"]]
        assert set(keys) == {"urban_forestry", "cool_roofs", "cool_pavements", "water_mist", "green_transit"}

        # Modes
        assert "modes" in data
        assert set(data["modes"].keys()) == {"equity", "vulnerable", "utilitarian", "cooling"}

        # Wards
        assert "wards" in data
        assert len(data["wards"]) == 15
        assert data["wards"][0]["priority_rank"] == 1
        assert data["wards"][-1]["priority_rank"] == 15

        # Check caps exist on all wards
        for w in data["wards"]:
            assert "caps_cr" in w
            for k in keys:
                assert k in w["caps_cr"]
                assert w["caps_cr"][k] >= 0

        assert data["max_useful_budget_cr"] > 0


class TestBudgetOptimizationModes:
    @pytest.mark.parametrize("mode", ["equity", "vulnerable", "utilitarian", "cooling"])
    def test_all_modes_solve(self, mode):
        """Verify each optimization mode solves cleanly and spends budget."""
        payload = {
            "total_budget_cr": 25.0,
            "optimization_mode": mode,
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 200, f"Mode {mode} failed: {resp.text}"
        data = resp.json()

        summary = data["summary"]
        assert summary["optimization_mode"] == mode
        assert summary["total_budget_allocated_cr"] <= 25.0 + 1e-5
        assert summary["total_budget_allocated_cr"] > 23.5  # High capital utilization
        assert summary["wards_funded"] > 0
        assert summary["total_person_degrees_relieved"] > 0

        # Wards allocations
        assert len(data["ward_allocations"]) == summary["wards_funded"]
        for w in data["ward_allocations"]:
            assert w["allocated_budget_cr"] > 0
            assert w["cooling_achieved_c"] > 0
            assert w["post_intervention_lst_c"] < w["baseline_lst_c"]


class TestBudgetConstraintsAndFilters:
    def test_equity_floor_enforcement(self):
        """Verify minimum equity floor percentage directed to top-k priority wards."""
        payload = {
            "total_budget_cr": 20.0,
            "optimization_mode": "utilitarian",
            "equity_floor_pct": 50.0,
            "top_priority_wards": 5,
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 200
        summary = resp.json()["summary"]
        assert summary["share_to_top_priority_wards_pct"] >= 49.0

    def test_intervention_exclusion(self):
        """Verify setting weight to 0 completely excludes an intervention."""
        payload = {
            "total_budget_cr": 20.0,
            "optimization_mode": "equity",
            "intervention_weights": {
                "urban_forestry": 1.0,
                "cool_roofs": 0.0,  # Excluded
                "cool_pavements": 1.0,
                "water_mist": 1.0,
                "green_transit": 1.0,
            },
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 200
        mix = resp.json()["summary"]["intervention_mix_cr"]
        assert mix["cool_roofs"] == 0.0

    def test_max_share_pct_balance(self):
        """Verify keep balanced cap prevents any one intervention exceeding max_share_pct."""
        max_share = 45.0
        budget = 30.0
        payload = {
            "total_budget_cr": budget,
            "optimization_mode": "cooling",
            "max_share_pct": max_share,
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 200
        mix = resp.json()["summary"]["intervention_mix_cr"]
        for k, v in mix.items():
            assert v <= (max_share / 100.0) * budget + 1e-5, f"{k} exceeded max share: {v} > {max_share}%"

    def test_ward_inclusion_subset(self):
        """Verify funds are strictly confined to selected wards."""
        selected = [
            "admin-ward-08-kasbavishrambaugwada",
            "admin-ward-12-bhavani-peth",
            "admin-ward-11-bibwewadi",
        ]
        payload = {
            "total_budget_cr": 10.0,
            "optimization_mode": "equity",
            "ward_inclusion": selected,
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 200
        allocations = resp.json()["ward_allocations"]
        funded_ids = {w["ward_id"] for w in allocations}
        assert funded_ids.issubset(set(selected))

    def test_discrete_units_are_integers(self):
        """Verify discrete interventions (water mist nodes, transit shelters) allocate integer units."""
        payload = {
            "total_budget_cr": 35.0,
            "optimization_mode": "vulnerable",
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 200
        for w in resp.json()["ward_allocations"]:
            inv = w["investments"]
            if "water_mist" in inv:
                nodes = inv["water_mist"]["units_nodes"]
                assert abs(nodes - round(nodes)) < 1e-5
                assert abs(nodes * bo.UNIT_COST_CR["water_mist"] - inv["water_mist"]["cost_cr"]) < 1e-5
            if "green_transit" in inv:
                shelters = inv["green_transit"]["units_shelters"]
                assert abs(shelters - round(shelters)) < 1e-5
                assert abs(shelters * bo.UNIT_COST_CR["green_transit"] - inv["green_transit"]["cost_cr"]) < 1e-5


class TestEdgeCasesAndValidation:
    def test_minimum_budget(self):
        """Verify minimum budget limit (0.25 Cr) executes without error."""
        resp = client.post("/api/budget-optimizer/solve", json={"total_budget_cr": 0.25})
        assert resp.status_code == 200
        assert resp.json()["summary"]["total_budget_allocated_cr"] <= 0.25 + 1e-5

    def test_maximum_budget(self):
        """Verify maximum budget limit (100.0 Cr) executes and respects caps."""
        resp = client.post("/api/budget-optimizer/solve", json={"total_budget_cr": 100.0})
        assert resp.status_code == 200
        summary = resp.json()["summary"]
        assert summary["total_budget_allocated_cr"] <= 100.0 + 1e-5
        assert summary["wards_funded"] == 15

    def test_invalid_budget_low_raises_422(self):
        """Verify budget < 0.25 Cr returns 422 Unprocessable Entity."""
        resp = client.post("/api/budget-optimizer/solve", json={"total_budget_cr": 0.1})
        assert resp.status_code == 422

    def test_invalid_budget_high_raises_422(self):
        """Verify budget > 100 Cr returns 422 Unprocessable Entity."""
        resp = client.post("/api/budget-optimizer/solve", json={"total_budget_cr": 150.0})
        assert resp.status_code == 422

    def test_unknown_intervention_raises_422(self):
        """Verify unknown intervention key raises 422."""
        payload = {
            "total_budget_cr": 10.0,
            "intervention_weights": {"magic_cooling_clouds": 1.0},
        }
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        assert resp.status_code == 422
        assert "unknown interventions" in resp.text.lower()

    def test_speed_and_performance(self):
        """Verify solving a 50 Cr complex scenario completes in under 2 seconds."""
        payload = {
            "total_budget_cr": 50.0,
            "optimization_mode": "equity",
            "equity_floor_pct": 50.0,
            "top_priority_wards": 5,
            "max_share_pct": 50.0,
        }
        start = time.time()
        resp = client.post("/api/budget-optimizer/solve", json=payload)
        duration = time.time() - start
        assert resp.status_code == 200
        assert duration < 2.0, f"Solver took {duration:.2f}s, expected < 2.0s"
