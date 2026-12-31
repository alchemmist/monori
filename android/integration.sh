#!/bin/bash
set -eu
cd "$(dirname "$0")"
dir=$(mktemp -d)
port=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
env -i HOME="$dir" PATH="$PATH" MONORI_RECURRING=1 MONORI_DB="$dir/test.db" .local/venv/bin/python -m uvicorn monori.server.app.main:app --host 127.0.0.1 --port "$port" --no-access-log &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" || true; rm -rf "$dir"' EXIT
for i in {1..30}; do
    kill -0 "$pid"
    if curl -sf "http://127.0.0.1:$port/api/auth/oidc/status" >/dev/null; then break; fi
    sleep 1
done
kill -0 "$pid"
curl -fsS "http://127.0.0.1:$port/api/auth/oidc/status" >/dev/null
MONORI_DISPOSABLE_PORT="$port" ./gradlew -p host test --rerun-tasks
