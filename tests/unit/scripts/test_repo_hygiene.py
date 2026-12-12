"""Repository checks that run in CI with the unit tests: every tracked shell script is
executable in git (a script committed as 100644 breaks `make deploy` and the LaunchAgent on a
fresh clone), every workflow runs on a pinned runner image, and every Postgres image names one
exact release (the backup image's `pg_dump` and the server it backs up must agree, ADR 0024)."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
GIT = shutil.which("git")

# An image reference after `image:`, `FROM` or a quote, with an optional registry prefix. A host
# in a connection URL (`@postgres:5432`) is not one.
POSTGRES_IMAGE = re.compile(r"""(?:image:\s*|FROM\s+|["'])(?:[\w.-]+/)*postgres:([^\s"']+)""")
EXACT_RELEASE = re.compile(r"\d+\.\d+-alpine\d+\.\d+")
POSTGRES_IMAGE_FILES = (
    "compose.demo.yml",
    "compose.prod.yml",
    "deploy/backup/Dockerfile",
    "docker-compose.yml",
    "scripts/restore_check_ci.py",
    "tests/support/containers.py",
)
SKIPPED_DIRS = {"docs", "web", "node_modules", "__pycache__"}
SCANNED_SUFFIXES = (".yml", ".yaml", ".py", ".sh", ".toml")


@pytest.mark.skipif(GIT is None or not (ROOT / ".git").exists(), reason="needs a git checkout")
def test_every_tracked_shell_script_is_executable() -> None:
    listing = subprocess.run(  # noqa: S603  (fixed arguments)
        [str(GIT), "ls-files", "-s", "--", "*.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert listing, "no shell scripts tracked?"
    wrong = [line.split("\t")[1] for line in listing if not line.startswith("100755 ")]
    assert not wrong, f"not 100755 in git, fix with `git update-index --chmod=+x`: {wrong}"


def test_workflows_run_on_a_pinned_ubuntu() -> None:
    for workflow in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        runners = re.findall(r"runs-on:\s*(\S+)", workflow.read_text(encoding="utf-8"))
        assert runners, workflow.name
        assert set(runners) == {"ubuntu-24.04"}, (workflow.name, runners)


def postgres_image_tags() -> dict[str, list[str]]:
    """The Postgres image tags of every file that can name an image, by path. Documents, the web
    app and hidden directories other than `.github` (a virtualenv carries images of its own) are
    left out."""
    tags: dict[str, list[str]] = {}
    for directory, subdirs, files in os.walk(ROOT):
        subdirs[:] = [
            name
            for name in subdirs
            if name not in SKIPPED_DIRS and (name == ".github" or not name.startswith("."))
        ]
        for name in files:
            if (
                name.startswith("Dockerfile")
                or name == "Makefile"
                or name.endswith(SCANNED_SUFFIXES)
            ):
                path = Path(directory, name)
                found = POSTGRES_IMAGE.findall(path.read_text(encoding="utf-8"))
                if found:
                    tags[path.relative_to(ROOT).as_posix()] = found
    return tags


def test_every_postgres_image_is_one_exact_release() -> None:
    tags = postgres_image_tags()
    missing = [path for path in POSTGRES_IMAGE_FILES if path not in tags]
    assert not missing, f"no Postgres image found in {missing}: the scan does not see them"
    floating = {
        path: found
        for path, found in tags.items()
        if not all(EXACT_RELEASE.fullmatch(tag) for tag in found)
    }
    assert not floating, f"a Postgres image names a floating tag, not an exact release: {floating}"
    releases = {tag for found in tags.values() for tag in found}
    assert len(releases) == 1, f"the Postgres images name more than one release: {tags}"
