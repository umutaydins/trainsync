"""The daily limit of the bot's questions (ADR 0036) reaches the bot in both compose files (P9.9):
a limit that no compose file passes stays at its default in every container."""

from pathlib import Path

import pytest
import yaml

from tests.conftest import make_settings

REPO_ROOT = Path(__file__).parents[3]


@pytest.mark.parametrize("name", ["docker-compose.yml", "compose.prod.yml"])
def test_the_bot_gets_the_daily_limit_and_no_other_service_does(name: str) -> None:
    compose = yaml.safe_load((REPO_ROOT / name).read_text(encoding="utf-8"))
    passed = {
        service: spec["environment"]["ASSISTANT_DAILY_LIMIT"]
        for service, spec in compose["services"].items()
        if "ASSISTANT_DAILY_LIMIT" in (spec.get("environment") or {})
    }
    default = make_settings().assistant_daily_limit
    assert passed == {"bot": f"${{ASSISTANT_DAILY_LIMIT:-{default}}}"}
