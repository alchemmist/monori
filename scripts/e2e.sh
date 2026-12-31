#!/usr/bin/env bash
# e2e runner behind `make t-e2e`: brings up the isolated full stack
# (deploy/docker-compose.test.yml — real API + production web build + throwaway
# database), waits until it answers, runs the Playwright suite against it and
# always tears the stack down, even on failure. Local and CI run this same
# script — CI only adds toolchain caching around it.
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE=${COMPOSE:-"docker compose"}
project=monori-e2e
default_port=8078
if [ "${1:-}" = --visual ]; then
  project=monori-visual
  default_port=8079
elif [ "${1:-}" = --flaky ]; then
  project=monori-flaky
  default_port=8080
fi

export E2E_PORT=${E2E_PORT:-$default_port}
BASE_URL=${E2E_BASE_URL:-"http://localhost:${E2E_PORT}"}
if [ -z "${CONTAINER_PLATFORM:-}" ]; then
  case "$(uname -m)" in
  arm64 | aarch64) CONTAINER_PLATFORM=linux/arm64 ;;
  x86_64 | amd64) CONTAINER_PLATFORM=linux/amd64 ;;
  *)
    echo "unsupported container architecture: $(uname -m)" >&2
    exit 1
    ;;
  esac
fi
export CONTAINER_PLATFORM

stack() {
  # shellcheck disable=SC2086 # COMPOSE is intentionally two words ("docker compose")
  $COMPOSE -f deploy/docker-compose.test.yml -p "$project" "$@"
}

pool=""
cleanup() {
  if [[ -n "$pool" ]]; then rm -rf -- "$pool"; fi
  stack down --volumes --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT

stack up --build --detach

echo "waiting for the e2e stack on ${BASE_URL} ..."
ready=""
for _ in $(seq 1 120); do
  if curl -fsS --connect-timeout 1 --max-time 2 "${BASE_URL}/openapi.json" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done

if [ -z "$ready" ]; then
  echo "e2e stack did not become healthy" >&2
  stack logs
  exit 1
fi

if [ "$project" = monori-visual ]; then
  shift
  umask 077
  pool=$(mktemp -d)
  mkdir "$pool/visual"
  stack exec -T -e MONORI_FIXTURE_TARGET=visual-compose back .venv/bin/python -m monori.server.fixtures.offline |
    split -a 4 -d -l 1 - "$pool/visual/"
  for file in "$pool/visual/"*; do mv "$file" "$file.json"; done
  runtime=${COMPOSE%% *}
  "${runtime%-compose}" run --rm --init --network "container:$(stack ps -q front)" --shm-size=1g \
    --user "$(id -u):$(id -g)" -e HOME=/tmp -e TZ=UTC \
    -v "$pool:/private-browser" -e E2E_HOUSEHOLDS=/private-browser -v "$PWD/web:/web" -w /web mcr.microsoft.com/playwright:v1.66.1-noble \
    node node_modules/@playwright/test/cli.js test -c playwright.visual.config.ts "$@"
  exit
fi

if [ "$project" = monori-flaky ]; then
  (cd web && npx playwright install chromium)
  E2E_BASE_URL="$BASE_URL" uv run --locked python -m monori.ci.quality_graph.checks.flaky_tests "$2"
  exit
fi

# subshell: the cleanup trap resolves the compose file relative to the repo
# root, so the script's own cwd must not move
(
  cd web
  npx playwright install chromium
  E2E_BASE_URL="$BASE_URL" npx playwright test "$@"
)
