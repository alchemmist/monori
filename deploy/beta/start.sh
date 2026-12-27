#!/bin/bash
set -eu
export MONORI_DATABASE_URL="${KOSM_POSTGRES_DSN:?Missing preview database}"
umask 077
mkdir -p /tmp/monori
.venv/bin/python prepare.py
if [[ -z "${MONORI_ENCRYPTION_KEY:-}" ]]; then
    MONORI_ENCRYPTION_KEY=$(.venv/bin/python -c 'from monori.server.fixtures.preview import connection_key; print(connection_key())')
fi
export MONORI_ENCRYPTION_KEY="${MONORI_ENCRYPTION_KEY:?Missing preview connection key}"
unset KOSM_POSTGRES_DSN
export MONORI_REVIEWER_EMAIL=reviewer@example.invalid
env -u MONORI_ENCRYPTION_KEY -u MONORI_DATABASE_URL .venv/bin/uvicorn monori.server.app.sync_service:app --host 127.0.0.1 --port 8010 &
worker=$!
api=''
trap '
    kill "$worker" ${api:+"$api"} 2>/dev/null || true
    wait || true
' EXIT
trap 'exit 143' TERM INT
.venv/bin/python - <<'PYTHON'
import json
import time
from urllib.request import urlopen

for _ in range(60):
    try:
        with urlopen("http://127.0.0.1:8010/health", timeout=1) as response:
            if json.load(response) == {"ok": True}:
                break
    except OSError:
        pass
    time.sleep(1)
else:
    raise SystemExit("Preview sync worker did not become ready")
PYTHON
.venv/bin/uvicorn monori.server.app.main:app --host 0.0.0.0 --port 8000 &
api=$!
wait -n "$worker" "$api"
exit 1
