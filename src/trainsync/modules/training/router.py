"""`/v1/training`: exercises, programs, workouts and sets, progress and body metrics."""

from fastapi import APIRouter

from trainsync.modules.training.routes import (
    body_metrics,
    exercises,
    next_day,
    planning,
    program_versions,
    programs,
    progress,
    sets,
    workouts,
)

ROUTERS: tuple[APIRouter, ...] = (
    exercises.router,
    planning.router,
    next_day.router,
    programs.router,
    program_versions.router,
    workouts.router,
    sets.router,
    progress.router,
    body_metrics.router,
)
