#!/bin/bash
# Start on the development machine, not on the device. Never use a default Monori DB.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(mktemp -d)
python=${MONORI_PYTHON:-$PWD/.local/venv/bin/python}
test -x "$python" || { echo 'Set MONORI_PYTHON to a Python with the server installed.'; exit 1; }
env -i PATH="$PATH" HOME="$root" MONORI_DB="$root/demo.sqlite" "$python" -m uvicorn monori.server.app.main:app --host 127.0.0.1 --port 18419 --no-access-log &
server=$!
cleanup() { kill "$server" 2>/dev/null || true; wait "$server" || true; rm -rf "$root"; }
trap cleanup EXIT
for i in {1..100}; do
    if lsof -nP -a -p "$server" -iTCP:18419 -sTCP:LISTEN >/dev/null; then
        "$python" mobile/seed.py
        echo 'Disposable demo only: http://127.0.0.1:18419  demo@example.org  synthetic-test'
        wait "$server"
        exit
    fi
    kill -0 "$server"
    sleep .1
done
exit 1
