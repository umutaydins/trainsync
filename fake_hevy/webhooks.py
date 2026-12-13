"""Sends one Hevy-style webhook: `POST {"workoutId": ...}` with the `Authorization` value the user
chose. Hevy wants a 200 within 5 seconds and retries later; retrying is up to the test."""

import asyncio
import time

import httpx
from pydantic import BaseModel

from fake_hevy.schemas import WebhookRequest


class WebhookDelivery(BaseModel):
    status: int | None
    latency_ms: float
    error: str | None = None

    @property
    def delivered(self) -> bool:
        return self.status == 200


async def deliver(request: WebhookRequest, http: httpx.AsyncClient) -> WebhookDelivery:
    started = time.perf_counter()
    try:
        # wait_for, not httpx timeouts: those don't apply to in-process ASGI targets.
        response = await asyncio.wait_for(
            http.post(
                request.target_url,
                json={"workoutId": request.workout_id},
                headers={"Authorization": request.authorization},
            ),
            request.timeout_s,
        )
    except (TimeoutError, httpx.TransportError) as exc:
        return WebhookDelivery(status=None, latency_ms=_ms(started), error=type(exc).__name__)
    return WebhookDelivery(status=response.status_code, latency_ms=_ms(started))


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)
