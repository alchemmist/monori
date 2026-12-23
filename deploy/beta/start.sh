#!/bin/sh
set -eu
export MONORI_DATABASE_URL="${KOSM_POSTGRES_DSN:?Missing preview database}"
umask 077
mkdir -p /tmp/monori
.venv/bin/python prepare.py
exec .venv/bin/uvicorn monori.server.app.main:app --host 0.0.0.0 --port 8000
