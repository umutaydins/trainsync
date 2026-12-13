"""fake_hevy sends Hevy's webhook: `{"workoutId": ...}` with the `Authorization` value that the
user chose."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request, Response

from fake_hevy.app import create_app
from fake_strava.clock import FakeClock

TARGET = "http://target/webhooks/hevy"


@dataclass
class Target:
    """A dummy receiver: records what arrives and answers with `status`."""

    status: int = 200
    received: list[tuple[dict[str, Any], str | None]] = field(default_factory=list)

    def app(self) -> FastAPI:
        app = FastAPI()

        @app.post("/webhooks/hevy")
        async def hook(request: Request) -> Response:
            self.received.append((await request.json(), request.headers.get("authorization")))
            return Response(status_code=self.status)

        return app


@pytest.fixture
def target() -> Target:
    return Target()


@pytest.fixture
async def fake(target: Target) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(clock=FakeClock(), webhook_transport=httpx.ASGITransport(app=target.app()))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake-hevy") as client:
        yield client


async def test_webhook_posts_the_workout_id_with_the_chosen_authorization(
    fake: httpx.AsyncClient, target: Target
) -> None:
    body = {"target_url": TARGET, "workout_id": "w-1", "authorization": "Bearer chosen-value"}
    delivery = (await fake.post("/_control/webhook", json=body)).json()
    assert delivery["status"] == 200
    assert target.received == [({"workoutId": "w-1"}, "Bearer chosen-value")]

    target.status = 500
    delivery = (await fake.post("/_control/webhook", json=body)).json()
    assert delivery["status"] == 500
    assert len(target.received) == 2
