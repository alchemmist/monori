#!/usr/bin/env bash
# Requires local PG binaries on PATH. Never connects to a network database.
set -euo pipefail
cd "$(dirname "$0")/../.."
unset DATABASE_URL MONORI_DATABASE_URL PGHOST PGHOSTADDR PGPORT PGSERVICE PGOPTIONS
export MONORI_TEST_CLUSTER
MONORI_TEST_CLUSTER=$(mktemp -d /tmp/monori-pgtests.XXXXXXXX)
cleanup() {
  pg_ctl -D "$MONORI_TEST_CLUSTER/db" stop -m fast >/dev/null || true
  rm -rf -- "$MONORI_TEST_CLUSTER"
}
trap cleanup EXIT
initdb -D "$MONORI_TEST_CLUSTER/db" --no-locale -E UTF8 >/dev/null
pg_ctl -D "$MONORI_TEST_CLUSTER/db" -l "$MONORI_TEST_CLUSTER/log" -o "-h '' -k $MONORI_TEST_CLUSTER -p 55442" start >/dev/null
createdb -h "$MONORI_TEST_CLUSTER" -p 55442 monori_test
createuser -h "$MONORI_TEST_CLUSTER" -p 55442 monori_console
createuser -h "$MONORI_TEST_CLUSTER" -p 55442 monori_app
psql -XAt -h "$MONORI_TEST_CLUSTER" -p 55442 -d monori_test -c 'SELECT system_identifier FROM pg_control_system()' >"$MONORI_TEST_CLUSTER/fixture-cluster"
if [[ ${1:-} == --browser ]]; then
  shift
  bash scripts/pgtests/browser.sh "$@"
  exit 0
fi
export_demo() {
  MONORI_FIXTURE_TARGET=private-pgtests uv run --locked --group test python -m monori.server.fixtures.export "$@"
}
if [[ ${1:-} == --export-demo ]]; then
  shift
  export_demo "$@"
  exit 0
fi
if [[ ${1:-} == --report ]]; then
  shift
  MONORI_FIXTURE_TARGET=private-pgtests uv run --locked --group test python -m monori.server.fixtures.report "$@"
  exit 0
fi
MONORI_FIXTURE_TARGET=private-pgtests uv run --locked --group test python -m monori.server.fixtures.report
export_demo >"$MONORI_TEST_CLUSTER/demo.json"
export_demo >"$MONORI_TEST_CLUSTER/repeated.json"
cmp "$MONORI_TEST_CLUSTER/demo.json" "$MONORI_TEST_CLUSTER/repeated.json"
cmp "$MONORI_TEST_CLUSTER/demo.json" web/src/demo/household.json || {
  echo 'Stale demo: regenerate with scripts/pgtests/run.sh --export-demo' >&2
  exit 1
}
export PYTHONPATH="$PWD/scripts/pgtests${PYTHONPATH:+:$PYTHONPATH}"
uv run --locked --group test pytest -p monori_pg_testplugin -q server/fixtures/tests/postgres*.py
if [[ ${1:-} == --fixtures-only ]]; then exit 0; fi
uv run --group test pytest -p monori_pg_testplugin -q scripts/pgtests/test_upgrade.py server/tests/integration "$@"
