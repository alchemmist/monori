#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

# Sources are trusted commits, never a PR checkout or a user-supplied DSN.
base=${1:?deployed commit}
homelab=${2:?trusted Homelab checkout}
[[ "$base" =~ ^[0-9a-f]{40}$ ]]
git merge-base --is-ancestor "$base" HEAD
python=${PREDECESSOR_PYTHON:-$PWD/.venv/bin/python}
candidate_python=${CANDIDATE_PYTHON:-$PWD/.venv/bin/python}
[[ "$python" = /* && "$candidate_python" = /* && -x "$python" && -x "$candidate_python" ]]
root=$(mktemp -d /tmp/monori-compat.XXXXXXXX)
cleanup() {
  if [[ -f "$root/pg/postmaster.pid" ]]; then pg_ctl -D "$root/pg" stop -m fast >/dev/null || return; fi
  rm -rf -- "$root"
}
trap cleanup EXIT
unset DATABASE_URL MONORI_DATABASE_URL PGHOST PGHOSTADDR PGPORT PGSERVICE PGOPTIONS PGUSER PGPASSWORD PGDATABASE
initdb -D "$root/pg" --no-locale -E UTF8 >/dev/null
pg_ctl -D "$root/pg" -l "$root/log" -o "-h '' -k $root -p 55442" start >/dev/null
export PGHOST=$root PGPORT=55442
for role in monori_owner monori_app monori_console; do createuser "$role"; done
createdb -O monori_owner monori_compat
dsn="postgresql:///monori_compat?host=$root&port=55442"
for version in old new; do
  revision=$base
  if [[ "$version" == new ]]; then revision=HEAD; fi
  mkdir -p "$root/$version/monori"
  git archive "$revision" server common deploy/beta | tar -xf - -C "$root/$version/monori"
done
(
  cd "$root/old/monori"
  MONORI_SCHEMA_REHEARSAL=1 KOSM_POSTGRES_DSN="$dsn&options=-crole%3Dmonori_owner" "$python" deploy/beta/prepare.py
)
psql -X -v ON_ERROR_STOP=1 "$dsn" <<'SQL'
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO monori_app;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM monori_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO monori_app;
SQL
probe() {
  local interpreter=$python
  if [[ $1 == new ]]; then interpreter=$candidate_python; fi
  env -i PGUSER=monori_app PATH="$PATH" HOME="$root" PYTHONPATH="$root/$1" MONORI_DATABASE_URL="$dsn" MONORI_DB="$root/test.db" \
    "$interpreter" scripts/release/probe_ledger.py "$root/$1" "$2"
}
migrate() {
  "$candidate_python" scripts/release/probe_schema.py "$root" "$homelab/charts/monori/files/schema_upgrade.py"
}
source scripts/release/rehearse-ledger.sh
rehearse_ledger old new "$root/live.log"
