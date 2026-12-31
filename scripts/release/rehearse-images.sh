#!/usr/bin/env bash
# Run only locally verified backend images against an ephemeral socket-only ledger.
set -euo pipefail
[[ $# == 6 ]] || {
  echo 'Usage: rehearse-images.sh HOMELAB PG_IMAGE_ID OLD_SHA OLD_DIGEST NEW_SHA NEW_DIGEST' >&2
  exit 2
}
hook=$1/charts/monori/files/schema_upgrade.py
pg=$2
[[ -f $hook && $pg =~ ^[0-9a-f]{64}$ ]]
backend() {
  local id
  [[ $1 =~ ^[0-9a-f]{40}$ && $2 =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
  id=$(podman images -a --no-trunc --format '{{.Digest}} {{.Id}}' | awk -v digest="$2" '$1 == digest {print $2}' | sort -u) || return 1
  [[ $id =~ ^[0-9a-f]{64}$ ]] || return 1
  [[ $(podman image inspect "$id" --format '{{.Digest}} {{index .Labels "org.opencontainers.image.revision"}} {{.Os}}/{{.Architecture}}') == "$2 $1 linux/amd64" ]] || return 1
  echo "$id"
}
old=$(backend "$3" "$4")
new=$(backend "$5" "$6")
[[ $3 != "$5" && $old != "$new" ]]
name="monori-probe-$$-$RANDOM"
root=/tmp/monori-compat.temporary
vol=$(podman volume create "$name-socket")
db=''
log=$(mktemp)
cleanup() {
  rm -f -- "$log"
  podman rm -f --ignore "$name-seed" >/dev/null || true
  if [[ -n $db ]]; then podman rm -f -v "$db" >/dev/null; fi
  podman volume rm "$vol" >/dev/null
}
trap cleanup EXIT
db=$(podman run --pull=never --network none -d --name "$name" -v "$vol:/var/run/postgresql:z" \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=monori_compat -e PGPORT=55442 \
  "$pg" -c listen_addresses='' -c port=55442)
for i in {1..30}; do
  if podman exec "$db" sh -c 'test "$(cat /proc/1/comm)" = postgres' &&
    podman exec "$db" pg_isready -h /var/run/postgresql -p 55442 -U postgres >/dev/null; then break; fi
  [[ $i != 30 ]] || exit 1
  sleep 1
done
podman exec -i "$db" psql -h /var/run/postgresql -p 55442 -U postgres -d monori_compat -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE monori_owner LOGIN;
CREATE ROLE monori_app LOGIN;
CREATE ROLE monori_console;
ALTER DATABASE monori_compat OWNER TO monori_owner;
SQL
run() {
  local dsn="postgresql:///monori_compat?host=$root&port=55442"
  local flags=(--rm)
  if [[ ${4:-} == seed ]]; then flags+=(--name "$name-seed"); fi
  podman run "${flags[@]}" --pull=never --network none --platform linux/amd64 --entrypoint /app/.venv/bin/python \
    -v "$vol:$root:z" -e PGUSER="$2" -e MONORI_DB=/tmp/probe.db -e MONORI_DATABASE_URL="$dsn" \
    -e MIGRATION_URL="$dsn" -i "$1" - "${@:3}"
}
run "$old" monori_owner <<'PY'
import os
from pathlib import Path
import psycopg
with psycopg.connect(os.environ['MONORI_DATABASE_URL']) as c:
    c.execute(Path('/app/server/postgres/0021_oidc_identities.sql').read_text())
    c.execute("INSERT INTO alembic_version VALUES ('0021')")
    c.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO monori_app')
    c.execute('REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM monori_app')
    c.execute('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO monori_app')
    c.execute("INSERT INTO category_group_types (type, transaction_sign, is_goal) VALUES ('income', 1, 0), ('expense', -1, 0), ('goal', -1, 1)")
PY
probe() {
  run "$1" monori_app "$root/work" "$2" --image <scripts/release/probe_ledger.py
}
run "$old" monori_owner <"$hook"
migrate() {
  run "$new" monori_owner <"$hook"
  run "$new" monori_owner <"$hook"
}
source scripts/release/rehearse-ledger.sh
rehearse_ledger "$old" "$new" "$log"
printf 'Isolated ledger checks passed: %s %s -> %s %s\n' "$3" "$4" "$5" "$6"
