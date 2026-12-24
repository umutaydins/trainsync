"""P9.7: the switch of the drafts and the explanations (ADR 0047): off by default, and the key of
the bot's questions turns nothing on."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from tests.conftest import make_settings

REPO_ROOT = Path(__file__).parents[3]


@pytest.mark.parametrize(
    ("switch", "key", "active"),
    [(False, "", False), (False, "sk-test", False), (True, "", False), (True, "sk-test", True)],
    ids=["neither", "the key alone", "the switch alone", "both"],
)
def test_it_is_on_with_the_switch_and_a_key(switch: bool, key: str, active: bool) -> None:
    settings = make_settings(proposals_llm_enabled=switch, anthropic_api_key=key)
    assert settings.proposals_llm_active is active


def test_by_default_it_is_off_with_ten_a_day() -> None:
    settings = make_settings(anthropic_api_key="sk-test")
    assert not settings.proposals_llm_active
    assert settings.proposals_llm_daily_limit == 10


@pytest.mark.parametrize("limit", [-1, 1001])
def test_a_limit_out_of_range_is_refused(limit: int) -> None:
    with pytest.raises(ValidationError, match="proposals_llm_daily_limit"):
        make_settings(proposals_llm_daily_limit=limit)
    assert make_settings(proposals_llm_daily_limit=0).proposals_llm_daily_limit == 0
    assert make_settings(proposals_llm_daily_limit=1000).proposals_llm_daily_limit == 1000


@pytest.mark.parametrize("name", ["docker-compose.yml", "compose.prod.yml"])
def test_the_api_gets_the_switch_and_the_key_and_the_worker_the_switch_alone(name: str) -> None:
    """A switch that the compose file does not pass can never be turned on (P9.19). Beside the
    bot, which answers questions with it, the key goes to the one service that drafts. The worker
    only shows the button of the explanation (P9.9)."""
    compose = yaml.safe_load((REPO_ROOT / name).read_text(encoding="utf-8"))
    passed: dict[str, Any] = {
        service: spec.get("environment") or {} for service, spec in compose["services"].items()
    }
    assert {s for s, env in passed.items() if "ANTHROPIC_API_KEY" in env} == {"api", "bot"}
    switch = {
        service: env["PROPOSALS_LLM_ENABLED"]
        for service, env in passed.items()
        if "PROPOSALS_LLM_ENABLED" in env
    }
    assert switch == dict.fromkeys(("api", "worker"), "${PROPOSALS_LLM_ENABLED:-false}")
    api = passed["api"]
    assert api["PROPOSALS_LLM_DAILY_LIMIT"] == "${PROPOSALS_LLM_DAILY_LIMIT:-10}"
    assert api["ANTHROPIC_API_KEY"] == "${ANTHROPIC_API_KEY:-}"
    assert api["ASSISTANT_MODEL"] == passed["bot"]["ASSISTANT_MODEL"]
