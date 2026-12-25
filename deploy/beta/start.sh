#!/bin/bash
set -eu
export MONORI_DATABASE_URL="${KOSM_POSTGRES_DSN:?Missing preview database}"
umask 077
mkdir -p /tmp/monori
.venv/bin/python prepare.py
env -u KOSM_POSTGRES_DSN -u MONORI_DATABASE_URL .venv/bin/uvicorn monori.server.app.sync_service:app --host 127.0.0.1 --port 8010 &
worker=$!
api=''
stop() {
    kill "$worker" ${api:+"$api"} 2>/dev/null || true
    wait || true
}
trap stop EXIT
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
