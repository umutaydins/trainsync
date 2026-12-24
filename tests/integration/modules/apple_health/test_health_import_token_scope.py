"""P9.3, ADR 0050, ADR 0011's update: the token of an import opens the two routes of its upload and
no other route, and nothing else opens those two. Every refused credential gets one and the same
answer, before the body of a piece is read.

What passes the refusals is the route's own answer (part 2).
"""

import json
import re
from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.modules.apple_health.conftest import NOW, Clock
from tests.integration.modules.apple_health.test_health_token_scope import PUBLIC
from tests.support.accounts import API_KEY, Account, client, login, signed_in
from tests.support.apple_health import UNKNOWN, new_token
from tests.support.health_imports import add_import, piece_path, upload_path
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.apple_health.import_schemas import CREDENTIAL_REFUSED, IMPORTS_PATH
from trainsync.modules.apple_health.models import HealthImport, ImportState
from trainsync.modules.auth.models import User

# The one answer to every refused credential, byte for byte.
REFUSED = json.dumps(
    {"code": "credential_refused", "detail": CREDENTIAL_REFUSED}, separators=(",", ":")
).encode()


class Body:
    """The bytes of a piece, sent as a stream that says whether anything read it."""

    def __init__(self) -> None:
        self.read = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.read = True
        yield b"PK\x03\x04 not a whole zip"


async def _put(app: FastAPI, path: str, headers: dict[str, str]) -> tuple[httpx.Response, bool]:
    body = Body()
    async with client(app, **headers) as browser:
        response = await browser.put(path, content=body)
    return response, body.read


# ---------------------------------------------------------------- nothing else opens the upload

# A value of the header, or what is done to the import or its account first.
CASES = (
    "no header",
    "an empty header",
    "the word Bearer alone",
    "Bearer and a space",
    "another scheme",
    "a token without Bearer",
    "an API key",
    "an API key after Bearer",
    "a session token",
    "a health token",
    "unknown",
    "of another import",
    "on a path of another import",
    "on a path that is no number",
    "on a path of 0",
    "on a path past the largest id",
    "run out",
    "of an import that has ended",
    "of an account marked deleted",
)


async def _headers(
    case: str, app: FastAPI, alice: Account, token: str, bobs: str
) -> dict[str, str]:
    bare = token.removeprefix("Bearer ")
    fixed = {
        "no header": {},
        "an empty header": {"Authorization": ""},
        "the word Bearer alone": {"Authorization": "Bearer"},
        "Bearer and a space": {"Authorization": "Bearer "},
        "another scheme": {"Authorization": f"Basic {bare}"},
        "a token without Bearer": {"Authorization": bare},
        "an API key": {"X-API-Key": API_KEY},
        "an API key after Bearer": {"Authorization": f"Bearer {API_KEY}"},
        "unknown": {"Authorization": UNKNOWN},
        "of another import": {"Authorization": bobs},
    }
    if case in fixed:
        return fixed[case]
    if case == "a session token":
        return {"Authorization": f"Bearer {(await login(app, alice))['token']}"}
    if case == "a health token":
        return {"Authorization": await new_token(app, alice)}
    return {"Authorization": token}


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("route", ["state", "piece"])
async def test_the_upload_refuses_every_other_credential_with_one_answer(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    bob: Account,
    case: str,
    route: str,
) -> None:
    """Alice's import is uploading and Bob's too, opened an hour later; Bob's token opens his
    own."""
    import_id, token = await add_import(sessionmaker, alice.id, NOW)
    bobs_id, bobs = await add_import(sessionmaker, bob.id, NOW + timedelta(hours=1))
    headers = await _headers(case, app, alice, token, bobs)
    path_id: object = {
        "on a path of another import": bobs_id,
        "on a path that is no number": "twelve",
        "on a path of 0": 0,
        "on a path past the largest id": 2**63,
    }.get(case, import_id)
    if case == "run out":  # the moment the upload ends
        clock.advance(hours=24)
    if case == "of an import that has ended":  # cancelled: its token is gone with it
        async with sessionmaker.begin() as session:
            await session.execute(
                update(HealthImport)
                .where(HealthImport.id == import_id)
                .values(state=ImportState.CANCELLED.value, token_hash=None, finished_at=NOW)
            )
    if case == "of an account marked deleted":  # and the token of the import still there
        async with sessionmaker.begin() as session:
            await session.execute(update(User).where(User.id == alice.id).values(deleted_at=NOW))

    if route == "state":
        async with client(app, **headers) as browser:
            response = await browser.get(f"/v1/health/imports/{path_id}")
        read = False
    else:
        response, read = await _put(app, f"/v1/health/imports/{path_id}/pieces/0", headers)

    assert (response.status_code, response.content) == (401, REFUSED)
    assert response.headers["www-authenticate"] == "Bearer"
    assert read is False
    async with client(app, Authorization=bobs) as his:
        assert (await his.get(upload_path(bobs_id))).status_code == 200


async def test_a_refusal_comes_before_the_offset_is_read(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    import_id, token = await add_import(sessionmaker, alice.id, NOW)
    response, read = await _put(app, f"{upload_path(import_id)}/pieces/-1", {})
    assert (response.status_code, response.content, read) == (401, REFUSED, False)
    # With the token it is the offset that is wrong.
    response, read = await _put(
        app, f"{upload_path(import_id)}/pieces/-1", {"Authorization": token}
    )
    assert (response.status_code, read) == (422, False)


@pytest.mark.parametrize("state", [ImportState.UPLOADING, ImportState.QUEUED, ImportState.READING])
async def test_the_token_opens_both_routes_of_its_import_while_it_has_not_ended(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    alice: Account,
    state: ImportState,
) -> None:
    """Up to the last moment of its upload: what it gets is the route's answer, here the state and
    a piece sent as a stream without its length."""
    import_id, token = await add_import(sessionmaker, alice.id, NOW, state)
    clock.advance(hours=24, microseconds=-1)
    async with client(app, Authorization=token) as browser:
        seen = await browser.get(upload_path(import_id))
    sent, _ = await _put(app, piece_path(import_id, 8 * 1024 * 1024), {"Authorization": token})
    assert (seen.status_code, seen.json()["id"], seen.json()["state"]) == (200, import_id, state)
    assert (sent.status_code, sent.json()["code"]) == (411, "length_required")


# ---------------------------------------------------------------- the token opens no other route


@pytest.fixture
async def everything_on(integration_settings: Settings, clock: Clock) -> AsyncIterator[FastAPI]:
    """Hevy and the drafts are on: switched off, their routes answer 404 to everybody."""
    app = create_app(
        integration_settings.model_copy(
            update={
                "hevy_enabled": True,
                "hevy_api_base_url": "http://hevy.invalid",
                "proposals_llm_enabled": True,
                "anthropic_api_key": SecretStr("sk-test"),
            }
        )
    )
    app.state.clock = clock
    async with LifespanManager(app):
        yield app


async def test_an_import_s_token_opens_its_upload_and_no_other_route(
    everything_on: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """Over every route of the API document, with the import's id where a path names one."""
    app = everything_on
    import_id, token = await add_import(sessionmaker, alice.id, NOW)
    open_to_it = set()
    walked = 0
    async with client(app, Authorization=token) as browser:
        for template, operations in app.openapi()["paths"].items():
            path = re.sub(r"\{\w+\}", "1", template.replace("{import_id}", str(import_id)))
            for method in operations:
                walked += 1
                response = await browser.request(method, path, json={})
                if response.status_code != 401:
                    open_to_it.add(f"{method.upper()} {template}")
    assert walked > 100
    assert open_to_it == PUBLIC | {
        "GET /v1/health/imports/{import_id}",
        "PUT /v1/health/imports/{import_id}/pieces/{offset}",
    }


# ---------------------------------------------------------------- the routes of a signed-in user

MINE = [
    ("POST", IMPORTS_PATH),
    ("GET", IMPORTS_PATH),
    ("GET", f"{IMPORTS_PATH}/{{id}}"),
    ("DELETE", f"{IMPORTS_PATH}/{{id}}"),
    ("POST", f"{IMPORTS_PATH}/{{id}}/token"),
]


# Signed in, with Alice's import uploading: another open waits for it, the rest is done.
SIGNED_IN = dict(zip(MINE, [409, 200, 200, 204, 201], strict=True))


@pytest.mark.parametrize(("method", "template"), MINE, ids=[f"{m} {p}" for m, p in MINE])
async def test_a_user_s_routes_refuse_a_caller_who_is_not_signed_in(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    method: str,
    template: str,
) -> None:
    import_id, token = await add_import(sessionmaker, alice.id, NOW)
    path = template.format(id=import_id)
    body = {"size": 1024} if method == "POST" and template == IMPORTS_PATH else None
    refusals = {
        "": "sign in or send a valid API key",
        token: "the session is invalid or has expired",  # not even with the import's token
    }
    for authorization, detail in refusals.items():
        headers = {"Authorization": authorization} if authorization else {}
        async with client(app, **headers) as anonymous:
            response = await anonymous.request(method, path, json=body)
        assert (response.status_code, response.json()) == (401, {"detail": detail})
    async with signed_in(app, alice) as api:  # it is the credential that was missing
        response = await api.request(method, path, json=body)
    assert response.status_code == SIGNED_IN[(method, template)], response.text


@pytest.mark.parametrize("size", [0, -1, 1.5, "1024", True, None])
async def test_an_open_refuses_a_size_that_is_no_whole_number_above_0(
    app: FastAPI, alice: Account, size: object
) -> None:
    async with signed_in(app, alice) as api:
        response = await api.post(IMPORTS_PATH, json={"size": size})
        assert response.status_code == 422
        assert (await api.post(IMPORTS_PATH, json={"size": 1})).status_code == 201
