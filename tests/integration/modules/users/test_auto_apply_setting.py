"""P9.5, ADR 0036, ADR 0045: `auto_apply_minor` of `/v1/me/settings`, each user's own choice
whether the weekly review applies minor changes without asking. Not chosen, it is the
deployment's `AUTO_APPLY_MINOR`."""

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.users.models import UserSettings

SETTINGS = "/v1/me/settings"


async def _read(api: httpx.AsyncClient) -> bool:
    answer = await api.get(SETTINGS)
    assert answer.status_code == 200, answer.text
    value: bool = answer.json()["auto_apply_minor"]
    return value


async def _choose(api: httpx.AsyncClient, value: bool | None) -> bool:
    answer = await api.patch(SETTINGS, json={"auto_apply_minor": value})
    assert answer.status_code == 200, answer.text
    chosen: bool = answer.json()["auto_apply_minor"]
    return chosen


@pytest.mark.parametrize("default", [False, True])
async def test_it_is_each_user_s_own_choice(
    default: bool,
    integration_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    app = create_app(integration_settings.model_copy(update={"auto_apply_minor": default}))
    async with (
        LifespanManager(app),
        signed_in(app, alice) as as_alice,
        signed_in(app, bob) as as_bob,
    ):
        assert (await _read(as_alice), await _read(as_bob)) == (default, default)
        # The other value than the default, so each step shows.
        assert await _choose(as_alice, not default) is not default
        assert (await _read(as_alice), await _read(as_bob)) == (not default, default)
        # Another setting leaves it; null goes back to the default.
        assert (await as_alice.patch(SETTINGS, json={"lang": "tr"})).status_code == 200
        assert await _read(as_alice) is not default
        assert await _choose(as_alice, None) is default
    async with sessionmaker() as session:
        stored = await session.get(UserSettings, alice.id)
        assert stored is not None
        assert stored.auto_apply_minor is None
        assert await session.get(UserSettings, bob.id) is None


def test_nobody_s_program_changes_unless_they_choose_it() -> None:
    """The default of a deployment that sets nothing."""
    assert Settings.model_fields["auto_apply_minor"].default is False
