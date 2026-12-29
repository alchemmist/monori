#!/usr/bin/env bash
# Called only by run.sh --browser after creation of its private PostgreSQL socket.
set -euo pipefail
umask 077
root=${MONORI_TEST_CLUSTER:?run through scripts/pgtests/run.sh}
[[ -f web/dist/index.html ]] || {
  echo 'Build the production web client first.' >&2
  exit 1
}
creds=$(mktemp -d /tmp/monori-browser.XXXXXXXX)
api=''
cleanup() {
  if [[ -n "$api" ]]; then
    kill "$api" 2>/dev/null || true
    wait "$api" || true
  fi
  rm -rf -- "$creds"
}
trap cleanup EXIT
uv sync --locked --group test --inexact
MONORI_DATABASE_URL="postgresql:///monori_test?host=$root&port=55442" MONORI_DB="$root/unused.sqlite" \
  MONORI_STATIC_DIR="$PWD/web/dist" .venv/bin/uvicorn monori.server.app.main:app --host 127.0.0.1 --port 0 >"$root/http.log" 2>&1 &
api=$!
for _ in {1..100}; do
  origin=$(grep -Eo 'http://127\.0\.0\.1:[0-9]+' "$root/http.log" | head -1 || true)
  if [[ -n "$origin" ]]; then break; fi
  sleep 0.1
done
[[ -n "$origin" ]] || {
  echo 'Local API failed to start' >&2
  exit 1
}
if [[ ${1:-} == --manual ]]; then
  MONORI_FOCUSED_COPIES=0 MONORI_HISTORICAL_COPIES=0 MONORI_FIXTURE_TARGET=private-pgtests \
    .venv/bin/python -m monori.server.fixtures.browser "$creds/pool" "$origin" 1
  printf 'Open %s\nPrivate login file: %s\nPress Enter to discard the database and login.\n' "$origin" "$creds/pool/0000.json"
  read -r _ || true
  exit 0
fi
MONORI_FOCUSED_COPIES="${E2E_ATTEMPTS:-2}" MONORI_HISTORICAL_COPIES="${E2E_ATTEMPTS:-2}" MONORI_FIXTURE_TARGET=private-pgtests .venv/bin/python -m monori.server.fixtures.browser "$creds/pool" "$origin" "${E2E_COPIES:-36}"
cd web
env -i E2E_PRIVATE_HISTORY=1 PATH="$PATH" HOME="$HOME" E2E_BASE_URL="$origin" E2E_HOUSEHOLDS="$creds/pool" \
  node_modules/.bin/playwright test --config playwright.household.config.ts "$@"
