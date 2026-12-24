"""P9.7, ADR 0047: the two routes of the language model answer `llm_disabled` unless the switch is
on and a key is set, and the process has no client of the provider until then."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, client, create_user, signed_in
from tests.support.lifters import add_lifter
from tests.support.llm import MODEL, FakeAnthropic, drafts, says
from trainsync.core.settings import Settings
from trainsync.entrypoints.api import app as api_app
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.anthropic import structured

DRAFT = "/v1/proposals/draft"
WISH = {"request": "Thursday has to be shorter."}
KEY = {"anthropic_api_key": SecretStr("sk-test")}
SWITCH = {"proposals_llm_enabled": True}
OFF: dict[str, dict[str, object]] = {
    "neither": {},
    "the key alone": {**KEY},
    "the switch alone": {**SWITCH},
}
ON: dict[str, object] = {**KEY, **SWITCH}


@asynccontextmanager
async def _running(settings: Settings, **fields: object) -> AsyncIterator[FastAPI]:
    app = create_app(settings.model_copy(update=fields))
    async with LifespanManager(app):
        yield app


async def _refused(response: httpx.Response) -> None:
    assert (response.status_code, response.json()) == (404, {"detail": "llm_disabled"})


@pytest.mark.parametrize("fields", OFF.values(), ids=OFF)
async def test_off_both_routes_say_so_before_they_look_at_the_request(
    integration_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    fields: dict[str, object],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    async with _running(integration_settings, **fields) as app:
        async with signed_in(app, alice) as api:
            for body in (WISH, {"request": ""}, {"request": "x" * 301}, {"wish": "more"}, {}, []):
                await _refused(await api.post(DRAFT, json=body))
            for proposal_id in ("1", "0", "one"):
                await _refused(await api.post(f"/v1/proposals/{proposal_id}/explanation"))
            page = (await api.get("/v1/proposals")).json()
            assert page["llm_enabled"] is False
        async with client(app) as anonymous:
            assert (await anonymous.post(DRAFT, json=WISH)).status_code == 401
            assert (await anonymous.post("/v1/proposals/1/explanation")).status_code == 401


async def test_on_the_request_is_looked_at(
    integration_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    async with _running(integration_settings, **ON) as app:
        async with signed_in(app, alice) as api:
            for body in ({"request": " \n "}, {"request": "x" * 301}, {**WISH, "goal": "more"}):
                assert (await api.post(DRAFT, json=body)).status_code == 422, body
            assert (await api.post("/v1/proposals/one/explanation")).status_code == 422
            assert (await api.get("/v1/proposals")).json()["llm_enabled"] is True
        async with client(app) as anonymous:
            assert (await anonymous.post(DRAFT, json=WISH)).status_code == 401
            assert (await anonymous.post("/v1/proposals/1/explanation")).status_code == 401


async def test_on_both_routes_do_their_work(
    integration_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Neither is a stub that answers 501, for a user with something to work on or without."""
    alice = await add_lifter(sessionmaker, "alice@example.com", ZoneInfo("UTC"))
    carol = await create_user(sessionmaker, "carol@example.com")
    async with _running(integration_settings, **ON) as app:
        app.state.llm = FakeAnthropic(
            drafts({"type": "rest", "day": 0, "place": 0, "rest_seconds": 120}),
            says("The rest gets longer."),
        ).model(app.state.settings)
        async with signed_in(app, Account(alice.id, "alice@example.com")) as api:
            drafted = await api.post(DRAFT, json=WISH)
            assert drafted.status_code == 200, drafted.text
            proposal = drafted.json()["proposal"]["id"]
            explained = await api.post(f"/v1/proposals/{proposal}/explanation")
            assert explained.status_code == 200, explained.text
            assert explained.json()["text"] == "The rest gets longer."
        async with signed_in(app, carol) as api:
            without = [
                await api.post(DRAFT, json=WISH),
                await api.post(f"/v1/proposals/{proposal}/explanation"),
            ]
        assert [(r.status_code, r.json()["detail"]) for r in without] == [
            (404, "no active program"),
            (404, "proposal not found"),
        ]


async def test_only_with_both_there_is_a_client_and_it_is_closed_at_the_end(
    integration_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = []

    def build(settings: Settings) -> object:
        made.append(structured.build_client(settings))
        return made[-1]

    monkeypatch.setattr(api_app, "build_client", build)
    for fields in OFF.values():
        async with _running(integration_settings, **fields) as app:
            assert app.state.llm is None
    assert made == []
    async with _running(integration_settings, **ON) as app:
        assert isinstance(app.state.llm, structured.LanguageModel)
        [sdk] = made
        assert (sdk.api_key, sdk.is_closed()) == ("sk-test", False)
        assert app.state.settings.assistant_model == MODEL
    assert sdk.is_closed()
