"""FastAPI routes for the Budget Allocator. Register in main.py with:

    from budget_routes import router as budget_router
    app.include_router(budget_router)
"""
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

try:                                   # works with `uvicorn backend.main:app` and `uvicorn main:app`
    from . import budget_optimizer as bo
except ImportError:
    import budget_optimizer as bo

router = APIRouter(prefix="/api/budget-optimizer", tags=["budget-optimizer"])


class SolveRequest(BaseModel):
    total_budget_cr: float = Field(25.0, ge=0.25, le=100.0)
    optimization_mode: Literal["equity", "vulnerable", "utilitarian", "cooling"] = "equity"
    equity_floor_pct: float = Field(0.0, ge=0.0, le=100.0,
                                    description="min % of budget for the top-priority wards")
    top_priority_wards: int = Field(5, ge=1, le=15)
    ward_inclusion: list[str] = Field(default_factory=lambda: ["all"])
    intervention_weights: dict[str, float] = Field(
        default_factory=lambda: {k: 1.0 for k in bo.INTERVENTIONS},
        description="0 excludes an intervention; >1 favours it",
    )
    max_share_pct: float | None = Field(None, gt=0.0, le=100.0,
                                        description="cap on any one intervention's share of the budget")


bo.load_engine()              # load the model once at startup, not on the first request


@router.get("/catalog")
def get_catalog():
    return bo.catalog()


@router.post("/solve")
async def solve(req: SolveRequest):
    unknown = set(req.intervention_weights) - set(bo.INTERVENTIONS)
    if unknown:
        raise HTTPException(422, f"unknown interventions: {sorted(unknown)}; use {bo.INTERVENTIONS}")
    try:
        return await run_in_threadpool(
            bo.solve,
            total_budget_cr=req.total_budget_cr,
            mode=req.optimization_mode,
            equity_floor_pct=req.equity_floor_pct,
            top_k=req.top_priority_wards,
            ward_ids=req.ward_inclusion,
            intervention_weights=req.intervention_weights,
            max_share_pct=req.max_share_pct,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
