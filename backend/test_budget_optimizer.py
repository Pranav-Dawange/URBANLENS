"""Run from backend/:  python -m pytest test_budget_optimizer.py -v"""
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

try:
    from backend import budget_optimizer as bo
    from backend.budget_routes import router
except ImportError:
    import budget_optimizer as bo
    from budget_routes import router


app = FastAPI()
app.include_router(router)
client = TestClient(app)


def test_catalog():
    r = client.get("/api/budget-optimizer/catalog")
    assert r.status_code == 200
    body = r.json()
    assert len(body["wards"]) == 15
    assert body["wards"][0]["priority_rank"] == 1
    assert body["wards"][0]["ward_id"] == "admin-ward-08-kasbavishrambaugwada"


def test_solve_spends_within_budget_and_caps():
    dataset = bo.load_dataset()
    wards_dict = {w["ward_id"]: w for w in dataset["wards"]}

    for mode in bo.MODES:
        out = bo.solve(25, mode=mode)
        s = out["summary"]
        assert s["total_budget_allocated_cr"] <= 25 + 1e-6
        assert s["total_budget_allocated_cr"] > 24          # nearly all money used

        for w in out["ward_allocations"]:
            wid = w["ward_id"]
            ward_raw = wards_dict[wid]
            assert w["allocated_budget_cr"] >= 0
            assert w["cooling_achieved_c"] >= 0

            # Reconcile intervention investments
            inv_sum = sum(v["cost_cr"] for v in w["investments"].values())
            assert abs(inv_sum - w["allocated_budget_cr"]) < 1e-3

            # Verify caps
            for k, v in w["investments"].items():
                json_key = bo.REV_KEY_MAP.get(k, k)
                max_c = ward_raw["interventions"].get(json_key, {}).get("max_cost_cr", 0.0)
                assert v["cost_cr"] <= max_c + 1e-3


def test_priority_monotonicity_standard_policy():
    """Higher-ranked wards must receive more funding under the standard priority-based policy."""
    out = bo.solve(25, mode="equity")
    by_rank = sorted(out["ward_allocations"], key=lambda r: r["priority_rank"])
    for i in range(len(by_rank) - 1):
        w_high = by_rank[i]
        w_low = by_rank[i + 1]
        assert w_high["allocated_budget_cr"] >= w_low["allocated_budget_cr"], (
            f"Monotonicity failed: Rank {w_high['priority_rank']} ({w_high['allocated_budget_cr']} Cr) "
            f"< Rank {w_low['priority_rank']} ({w_low['allocated_budget_cr']} Cr)"
        )


def test_equity_floor_respected():
    s = bo.solve(20, mode="utilitarian", equity_floor_pct=50)["summary"]
    assert s["share_to_top_priority_wards_pct"] >= 49.0


def test_excluded_intervention_gets_nothing():
    s = bo.solve(20, intervention_weights={"cool_roofs": 0})["summary"]
    assert s["intervention_mix_cr"]["cool_roofs"] == 0


def test_max_share():
    s = bo.solve(20, max_share_pct=60)["summary"]
    assert max(s["intervention_mix_cr"].values()) <= 0.6 * 20 + 1e-6


def test_ward_inclusion():
    out = bo.solve(5, ward_ids=["admin-ward-08-kasbavishrambaugwada", "admin-ward-12-bhavani-peth"])
    assert {w["ward_id"] for w in out["ward_allocations"]} <= {
        "admin-ward-08-kasbavishrambaugwada", "admin-ward-12-bhavani-peth"}


def test_discrete_units_are_whole():
    out = bo.solve(30, mode="vulnerable", max_share_pct=40)
    for w in out["ward_allocations"]:
        for k in ("water_mist", "green_transit"):
            if k in w["investments"]:
                v = w["investments"][k]
                units = next(x for key, x in v.items() if key.startswith("units"))
                assert abs(units * bo.UNIT_COST_CR[k] - v["cost_cr"]) < 1e-6


def test_api_solve_and_speed():
    t = time.time()
    r = client.post("/api/budget-optimizer/solve",
                    json={"total_budget_cr": 50, "optimization_mode": "equity", "equity_floor_pct": 50})
    assert r.status_code == 200
    assert time.time() - t < 10
    bad = client.post("/api/budget-optimizer/solve",
                      json={"total_budget_cr": 10, "intervention_weights": {"trees": 1}})
    assert bad.status_code == 422
