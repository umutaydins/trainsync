"""P9.3, ADR 0050: the settings of an Apple Health import, their bounds, and the folder they name:
both compose files pass each to the services that read it, mount the one volume there in those
two alone, and the image makes that folder for its user."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from tests.conftest import make_settings
from trainsync.core.settings import GIB, MIB, settings_error

REPO_ROOT = Path(__file__).parents[3]
FOLDER = "/var/lib/trainsync/imports"
VOLUME = "health-imports"
BOUNDS = (
    "HEALTH_IMPORT_MAX_BYTES",
    "HEALTH_IMPORT_TOTAL_BYTES",
    "HEALTH_IMPORT_MAX_XML_BYTES",
    "HEALTH_IMPORT_MAX_RATIO",
)
# Who gets them: in the local file the two services that read them, in production every service of
# the shared environment (`x-app-env`).
SERVICES = {
    "docker-compose.yml": {"api", "worker"},
    "compose.prod.yml": {"migrate", "api", "worker", "bot"},
}


def test_the_defaults() -> None:
    settings = make_settings()
    assert settings.health_import_dir == FOLDER
    assert (
        settings.health_import_max_bytes,
        settings.health_import_total_bytes,
        settings.health_import_max_xml_bytes,
        settings.health_import_max_ratio,
    ) == (1 * GIB, 3 * GIB, 4 * GIB, 100)


@pytest.mark.parametrize(
    ("name", "low", "high"),
    [
        ("health_import_max_bytes", 1 * MIB, 8 * GIB),
        ("health_import_max_xml_bytes", 1 * MIB, 16 * GIB),
        ("health_import_max_ratio", 10, 1000),
    ],
)
def test_a_bound_out_of_its_range_is_refused(name: str, low: int, high: int) -> None:
    room = {"health_import_total_bytes": 64 * GIB}  # so that the largest file has room
    for value in (low - 1, high + 1):
        with pytest.raises(ValidationError, match=name):
            make_settings(**{name: value}, **room)
    for value in (low, high):
        assert getattr(make_settings(**{name: value}, **room), name) == value


def test_all_files_together_take_one_of_the_largest_and_at_most_64_gib() -> None:
    largest = 2 * GIB
    with pytest.raises(ValidationError, match="health_import_total_bytes") as refused:
        make_settings(health_import_max_bytes=largest, health_import_total_bytes=largest - 1)
    # The refusal at start names the variable.
    assert "HEALTH_IMPORT_TOTAL_BYTES (invalid)" in settings_error(refused.value)
    both = make_settings(health_import_max_bytes=largest, health_import_total_bytes=largest)
    assert both.health_import_total_bytes == largest
    with pytest.raises(ValidationError, match="health_import_total_bytes"):
        make_settings(health_import_total_bytes=64 * GIB + 1)
    assert make_settings(health_import_total_bytes=64 * GIB).health_import_total_bytes == 64 * GIB


def _compose(name: str) -> dict[str, Any]:
    compose: dict[str, Any] = yaml.safe_load((REPO_ROOT / name).read_text(encoding="utf-8"))
    return compose


@pytest.mark.parametrize("name", list(SERVICES))
def test_the_compose_files_pass_each_bound_with_its_default(name: str) -> None:
    services = _compose(name)["services"]
    defaults = make_settings()
    for variable in BOUNDS:
        passed = {
            service: spec["environment"][variable]
            for service, spec in services.items()
            if variable in (spec.get("environment") or {})
        }
        default = getattr(defaults, variable.lower())
        assert passed == dict.fromkeys(SERVICES[name], f"${{{variable}:-{default}}}"), variable


def _mounts(spec: dict[str, Any]) -> list[tuple[str, str]]:
    """Source and target of each volume of a service, in either of compose's forms."""
    mounts = []
    for volume in spec.get("volumes", []):
        if isinstance(volume, str):
            source, target, *_ = volume.split(":")
            mounts.append((source, target))
        else:
            mounts.append((str(volume.get("source")), str(volume["target"])))
    return mounts


@pytest.mark.parametrize("name", list(SERVICES))
def test_the_api_and_the_worker_share_the_folder_and_nothing_else_mounts_it(name: str) -> None:
    compose = _compose(name)
    assert VOLUME in compose["volumes"]
    services = compose["services"]
    holding = {s for s, spec in services.items() if (VOLUME, FOLDER) in _mounts(spec)}
    assert holding == {"api", "worker"}
    # Writable: the API writes the pieces, the worker its staging file and the removal.
    for service in holding:
        assert f"{VOLUME}:{FOLDER}" in services[service]["volumes"]
    named = {s for s, spec in services.items() for source, _ in _mounts(spec) if source == VOLUME}
    assert named == {"api", "worker"}
    directory = {
        s: spec["environment"]["HEALTH_IMPORT_DIR"]
        for s, spec in services.items()
        if "HEALTH_IMPORT_DIR" in (spec.get("environment") or {})
    }
    assert directory == dict.fromkeys(("api", "worker"), FOLDER)


def test_the_local_api_knows_the_web_s_origin_as_the_worker_does() -> None:
    """The one origin that may upload (ADR 0011's update) is the one the worker links to."""
    services = _compose("docker-compose.yml")["services"]
    assert (
        services["api"]["environment"]["DASHBOARD_PUBLIC_URL"]
        == services["worker"]["environment"]["DASHBOARD_PUBLIC_URL"]
        == "${DASHBOARD_PUBLIC_URL:-http://localhost:3000}"
    )


def test_the_demo_has_no_folder_and_no_import() -> None:
    compose = (REPO_ROOT / "compose.demo.yml").read_text(encoding="utf-8")
    assert VOLUME not in yaml.safe_load(compose).get("volumes", {})
    assert "HEALTH_IMPORT" not in re.sub(r"#.*", "", compose)


def test_the_image_makes_the_folder_for_its_user_alone() -> None:
    """Docker copies the owner and the mode of the image's folder into a new volume."""
    lines = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    made = [i for i, line in enumerate(lines) if FOLDER in line]
    user = lines.index("USER app")
    assert made
    assert all(i < user for i in made)
    assert any(re.search(rf"install -d -o app -g app -m 700 {FOLDER}$", lines[i]) for i in made)


def test_a_folder_for_a_run_on_the_host_is_ignored_by_git() -> None:
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    [line] = [line for line in example.splitlines() if line.startswith("HEALTH_IMPORT_DIR=")]
    folder = line.split("=", 1)[1]
    assert not folder.startswith("/")
    ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert f"{folder}/" in ignored
