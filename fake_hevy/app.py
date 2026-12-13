"""fake_hevy HTTP app: the Hevy endpoints trainsync uses, with Hevy's field names and status codes.

Run: `uv run uvicorn fake_hevy.app:create_app --factory --port 8002`. Every `/v1` request needs
an `api-key` header of a seeded account (`fake-hevy-key-1`, ...); `/_control` is for tests.
"""

import asyncio
import math
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import Body, Depends, FastAPI, Header, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.routing import Match

from fake_hevy.config import FakeHevyConfig
from fake_hevy.schemas import (
    BodyMeasurementChange,
    FolderBody,
    NewTemplateBody,
    RoutineBody,
    WebhookRequest,
    WorkoutChange,
)
from fake_hevy.seed import FakeAccount
from fake_hevy.state import EPOCH, AccountWrite, FakeHevyState, UnknownReferenceError
from fake_hevy.webhooks import WebhookDelivery, deliver
from fake_strava.clock import Clock, SystemClock

API_PREFIX = "/v1"
CONTROL_PREFIX = "/_control"
PAGE_SIZE_MAX = 10
TEMPLATE_PAGE_SIZE_MAX = 100


class AccountLimitError(Exception):
    """A per-account limit on routine writes is reached: answered 429 with an empty body, as the
    fake's IP limit is. The fake's guess, not Hevy's documented answer."""


class HevyHTTPError(Exception):
    def __init__(self, status: int, error: str) -> None:
        super().__init__(status)
        self.status = status
        self.error = error


def get_state(request: Request) -> FakeHevyState:
    state: FakeHevyState = request.app.state.fake
    return state


StateDep = Annotated[FakeHevyState, Depends(get_state)]


def current_account(
    state: StateDep, api_key: Annotated[str | None, Header(alias="api-key")] = None
) -> FakeAccount:
    account = state.account(api_key)
    if account is None:
        raise HevyHTTPError(401, "Unauthorized")
    return account


AccountDep = Annotated[FakeAccount, Depends(current_account)]
PageDep = Annotated[int, Query(ge=1)]


def create_app(
    config: FakeHevyConfig | None = None,
    clock: Clock | None = None,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """`webhook_transport` lets tests deliver webhooks in-process (e.g. `httpx.ASGITransport`)."""
    app = FastAPI(title="fake_hevy", docs_url="/_docs", openapi_url="/_openapi.json")
    app.state.fake = FakeHevyState(config or FakeHevyConfig(), clock or SystemClock())
    app.state.webhook_transport = webhook_transport

    @app.exception_handler(HevyHTTPError)
    async def _hevy_error(_: Request, exc: HevyHTTPError) -> Response:
        return JSONResponse({"error": exc.error}, status_code=exc.status)

    @app.exception_handler(AccountLimitError)
    async def _limited(_: Request, exc: AccountLimitError) -> Response:
        return Response(status_code=429)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> Response:
        if request.url.path.startswith(API_PREFIX):
            return JSONResponse({"error": "Invalid request"}, status_code=400)
        return await request_validation_exception_handler(request, exc)

    app.add_middleware(BaseHTTPMiddleware, dispatch=_api_middleware)
    _add_workout_routes(app)
    _add_template_routes(app)
    _add_routine_routes(app)
    _add_control_routes(app)
    return app


async def _api_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if not request.url.path.startswith(API_PREFIX):
        return await call_next(request)
    state: FakeHevyState = request.app.state.fake
    if state.config.latency_ms > 0:
        await asyncio.sleep(state.config.latency_ms / 1000)
    if not state.consume_rate_limit():
        response = Response(status_code=429)  # Hevy: empty body, no Retry-After
    elif (status := state.injected_error()) is not None:
        response = JSONResponse({"error": "Internal Server Error"}, status_code=status)
    else:
        response = await call_next(request)
    state.record(f"{request.method} {_route_template(request)}", response.status_code)
    return response


def _route_template(request: Request) -> str:
    for route in request.app.router.routes:
        match, _ = route.matches(request.scope)
        if match == Match.FULL:
            path: str = getattr(route, "path", request.url.path)
            return path
    return request.url.path


def limit_account(state: FakeHevyState, account: FakeAccount, kind: AccountWrite) -> None:
    if state.account_limit_reached(account, kind):
        raise AccountLimitError(kind)


def stored(state: FakeHevyState, account: FakeAccount, kind: AccountWrite | None) -> None:
    """After a write was stored: counted against the account's limit, and its answer lost when
    `lose_create_answers` says so (the write stays)."""
    if kind is not None:
        state.count_account_write(account, kind)
    if state.lose_answer():
        raise HevyHTTPError(502, "Bad Gateway")


def page_of(
    items: Sequence[dict[str, Any]], page: int, page_size: int, maximum: int, name: str
) -> dict[str, Any]:
    if not 1 <= page_size <= maximum:
        raise HevyHTTPError(400, "Invalid page size")
    start = (page - 1) * page_size
    return {
        "page": page,
        "page_count": max(1, math.ceil(len(items) / page_size)),
        name: list(items[start : start + page_size]),
    }


def _add_workout_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/user/info")
    async def user_info(account: AccountDep) -> dict[str, Any]:
        return account.user_json()

    @app.get(f"{API_PREFIX}/workouts/events")
    async def workout_events(
        state: StateDep,
        account: AccountDep,
        page: PageDep = 1,
        page_size: Annotated[int, Query(alias="pageSize")] = PAGE_SIZE_MAX,
        since: str = "1970-01-01T00:00:00Z",
    ) -> dict[str, Any]:
        try:
            moment = datetime.fromisoformat(since)
        except ValueError as exc:
            raise HevyHTTPError(400, "Invalid since") from exc
        if moment.tzinfo is None:
            raise HevyHTTPError(400, "Invalid since")
        return page_of(
            state.events(account, max(moment, EPOCH)), page, page_size, PAGE_SIZE_MAX, "events"
        )

    @app.get(f"{API_PREFIX}/workouts/count")
    async def workout_count(account: AccountDep) -> dict[str, int]:
        return {"workout_count": len(account.workouts)}

    @app.get(f"{API_PREFIX}/workouts/{{workout_id}}")
    async def workout(account: AccountDep, workout_id: str) -> dict[str, Any]:
        found = account.workouts.get(workout_id)
        if found is None:
            raise HevyHTTPError(404, "Workout not found")
        return found.to_json()

    @app.get(f"{API_PREFIX}/body_measurements")
    async def body_measurements(
        state: StateDep,
        account: AccountDep,
        page: PageDep = 1,
        page_size: Annotated[int, Query(alias="pageSize")] = PAGE_SIZE_MAX,
    ) -> dict[str, Any]:
        items = [m.to_json() for m in state.body_measurements(account)]
        return page_of(items, page, page_size, PAGE_SIZE_MAX, "body_measurements")


def _add_template_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/exercise_templates")
    async def exercise_templates(
        state: StateDep,
        account: AccountDep,
        page: PageDep = 1,
        page_size: Annotated[int, Query(alias="pageSize")] = TEMPLATE_PAGE_SIZE_MAX,
    ) -> dict[str, Any]:
        items = [t.to_json() for t in state.templates(account)]
        return page_of(items, page, page_size, TEMPLATE_PAGE_SIZE_MAX, "exercise_templates")

    @app.post(f"{API_PREFIX}/exercise_templates")
    async def create_template(
        state: StateDep, account: AccountDep, body: NewTemplateBody
    ) -> Response:
        """Answered as Hevy is reported to answer (not as its document says): 200 with the new
        id as bare text, `text/html`."""
        fields = body.exercise
        try:
            template_id = state.create_template(
                account,
                title=fields.title,
                exercise_type=fields.exercise_type,
                equipment=fields.equipment_category,
                muscle=fields.muscle_group,
                other_muscles=fields.other_muscles,
            )
        except UnknownReferenceError as exc:
            raise HevyHTTPError(400, f"Invalid {exc}") from exc
        stored(state, account, None)
        return Response(template_id, media_type="text/html")


def _add_routine_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/routines")
    async def routines(
        account: AccountDep,
        page: PageDep = 1,
        page_size: Annotated[int, Query(alias="pageSize")] = PAGE_SIZE_MAX,
    ) -> dict[str, Any]:
        items = [r.to_json() for r in account.routines.values()]
        return page_of(items, page, page_size, PAGE_SIZE_MAX, "routines")

    @app.post(f"{API_PREFIX}/routines", status_code=201)
    async def create_routine(
        state: StateDep, account: AccountDep, body: RoutineBody
    ) -> dict[str, Any]:
        limit_account(state, account, "routine_create")
        try:
            routine = state.save_routine(account, body.routine)
        except UnknownReferenceError as exc:
            raise HevyHTTPError(400, f"Invalid {exc}") from exc
        stored(state, account, "routine_create")
        return {"routine": routine.to_json()}

    @app.put(f"{API_PREFIX}/routines/{{routine_id}}")
    async def update_routine(
        state: StateDep, account: AccountDep, routine_id: str, body: RoutineBody
    ) -> dict[str, Any]:
        limit_account(state, account, "routine_update")
        try:
            routine = state.save_routine(account, body.routine, routine_id)
        except KeyError as exc:
            raise HevyHTTPError(404, "Routine doesn't exist or doesn't belong to the user") from exc
        except UnknownReferenceError as exc:
            raise HevyHTTPError(400, f"Invalid {exc}") from exc
        stored(state, account, "routine_update")
        return {"routine": routine.to_json()}

    @app.get(f"{API_PREFIX}/routine_folders")
    async def routine_folders(
        account: AccountDep,
        page: PageDep = 1,
        page_size: Annotated[int, Query(alias="pageSize")] = PAGE_SIZE_MAX,
    ) -> dict[str, Any]:
        items = [f.to_json() for f in account.folders.values()]
        return page_of(items, page, page_size, PAGE_SIZE_MAX, "routine_folders")

    @app.post(f"{API_PREFIX}/routine_folders", status_code=201)
    async def create_folder(
        state: StateDep, account: AccountDep, body: FolderBody
    ) -> dict[str, Any]:
        limit_account(state, account, "folder_create")
        folder = state.create_folder(account, body.routine_folder.title)
        stored(state, account, "folder_create")
        return folder.to_json()


def _add_control_routes(app: FastAPI) -> None:
    @app.get(f"{CONTROL_PREFIX}/config")
    async def get_config(state: StateDep) -> dict[str, Any]:
        return state.config.model_dump()

    @app.post(f"{CONTROL_PREFIX}/config")
    async def set_config(request: Request, state: StateDep) -> Response:
        changes = await request.json()
        if not isinstance(changes, dict):
            return JSONResponse({"detail": "config must be a JSON object"}, status_code=422)
        try:
            return JSONResponse(state.update_config(changes).model_dump())
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.post(f"{CONTROL_PREFIX}/reset")
    async def reset(state: StateDep) -> dict[str, Any]:
        state.reset()
        return {"status": "reset", "accounts": len(state.accounts)}

    @app.get(f"{CONTROL_PREFIX}/stats")
    async def stats(state: StateDep) -> dict[str, Any]:
        return state.stats_json()

    @app.post(f"{CONTROL_PREFIX}/workouts")
    async def change_workout(change: WorkoutChange, state: StateDep) -> Response:
        try:
            workout = state.change_workout(change)
        except KeyError as exc:
            return JSONResponse({"detail": f"unknown {exc.args[0]}"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=422)
        return JSONResponse(
            {
                "action": change.action,
                "account": change.account,
                "id": change.id if workout is None else workout.id,
                "workout": None if workout is None else workout.to_json(),
            }
        )

    @app.post(f"{CONTROL_PREFIX}/body_measurements")
    async def change_body_measurement(change: BodyMeasurementChange, state: StateDep) -> Response:
        """The user enters, changes or deletes a body measurement in the Hevy app (P9.16)."""
        try:
            entry = state.change_measurement(change)
        except KeyError as exc:
            return JSONResponse({"detail": f"unknown {exc.args[0]}"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=422)
        return JSONResponse(
            {
                "action": change.action,
                "account": change.account,
                "date": None if change.day is None else change.day.isoformat(),
                "body_measurement": None if entry is None else entry.to_json(),
            }
        )

    @app.post(f"{CONTROL_PREFIX}/keys/rotate")
    async def rotate_key(
        account: Annotated[int, Body(embed=True, ge=1)], state: StateDep
    ) -> Response:
        """The user makes a new key for the account on Hevy's site; the old one stops working."""
        try:
            key = state.rotate_key(account)
        except KeyError as exc:
            return JSONResponse({"detail": f"unknown {exc.args[0]}"}, status_code=404)
        return JSONResponse({"account": account, "key": key})

    @app.post(f"{CONTROL_PREFIX}/webhook")
    async def send_webhook(body: WebhookRequest, request: Request) -> WebhookDelivery:
        transport: httpx.AsyncBaseTransport | None = request.app.state.webhook_transport
        async with httpx.AsyncClient(transport=transport) as http:
            return await deliver(body, http)
