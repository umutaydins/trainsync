"""`/v1/nutrition`: foods (local + Open Food Facts lookup), food log, profile, summaries, the
expenditure estimate.

Energy balance is an estimate (ADR 0019); see `routes/summary.py`. So is the expenditure from the
food log and the weights (ADR 0046); see `routes/tdee.py`. The schemas live in `schemas/`, the
route groups in `routes/`.
"""

from fastapi import APIRouter

from trainsync.modules.nutrition.routes import favorites, foods, log, lookup, profile, summary, tdee

ROUTERS: tuple[APIRouter, ...] = (
    foods.router,
    lookup.router,
    favorites.router,
    log.router,
    profile.router,
    summary.router,
    tdee.router,
)
