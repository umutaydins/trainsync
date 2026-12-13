#!/usr/bin/env bash
# Run make targets in a local Linux container, the way CI runs them on Ubuntu, for a machine where
# `make verify` cannot run natively (Windows: no POSIX shell for tests/unit/scripts/, no time-zone
# data). The container gets a copy of the working tree without .env files, .venv and the tool
# caches (only what `git ls-files -co --exclude-standard` lists, plus .git), and the Docker socket
# for the integration tests. Every target runs, also after one has failed; one result line each.
#
# Usage: scripts/verify_linux.sh [target ...]   (default: verify; `make verify-linux` passes
#        lint typecheck test-unit test-integration coverage)
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE=${VERIFY_IMAGE:-trainsync-verify:local}
BASE_IMAGE=ghcr.io/astral-sh/uv:python3.12-bookworm-slim  # the base image Dockerfile names
CACHE_VOLUME=trainsync-verify-uv
LABEL=trainsync.verify=1

if [ "$#" -gt 0 ]; then targets=("$@"); else targets=(verify); fi

# Git Bash rewrites arguments that look like paths; Docker Desktop wants a Windows path for the
# working tree and the Linux path of its own socket.
case "$(uname -s)" in
  MINGW* | MSYS* | CYGWIN*)
    export MSYS_NO_PATHCONV=1
    repo=$(pwd -W)
    ;;
  *) repo=$(pwd) ;;
esac

echo "verify-linux: building $IMAGE"
docker build --quiet --tag "$IMAGE" - >/dev/null <<EOF
FROM $BASE_IMAGE
RUN apt-get update \\
 && apt-get install --yes --no-install-recommends make git ca-certificates iproute2 \\
 && rm -rf /var/lib/apt/lists/* \\
 && git config --system --add safe.directory "*"
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
EOF

# Runs inside the container. $@ are the make targets.
inner=$(
  cat <<'EOF'
set -uo pipefail
mkdir -p /work
cd /src
# --ignore-failed-read: a tracked file deleted in the working tree is skipped, not fatal.
git ls-files -z -co --exclude-standard \
  | tar --null --files-from=- --ignore-failed-read -cf - \
  | tar -xf - -C /work \
  && cp -a /src/.git /work/.git \
  || { echo "verify-linux: copying the working tree failed" >&2; exit 2; }
cd /work
make install >/dev/null || { echo "verify-linux: make install failed" >&2; exit 2; }
results=()
failed=0
for target in "$@"; do
  started=$(date +%s)
  if make "$target"; then outcome=OK; else outcome=FAILED; failed=1; fi
  results+=("verify-linux: $target $outcome ($(( $(date +%s) - started )) s)")
done
printf '%s\n' "${results[@]}"
exit "$failed"
EOF
)

echo "verify-linux: running ${targets[*]}"
status=0
# bridge_ip: the integration tests reach their test containers on the containers' own bridge
# addresses; host.docker.internal and the bridge gateway were slow or refused (P9.11, E2).
docker run --rm --label "$LABEL" \
  -v "$repo:/src:ro" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$CACHE_VOLUME:/root/.cache/uv" \
  -e TESTCONTAINERS_CONNECTION_MODE=bridge_ip \
  "$IMAGE" bash -c "$inner" verify-linux "${targets[@]}" || status=$?

if [ "$status" -eq 0 ]; then echo "verify-linux: OK"; else echo "verify-linux: FAILED" >&2; fi
exit "$status"
