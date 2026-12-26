#!/usr/bin/env bash
set -euo pipefail
npm install --global npm@11.6.2
npm install --no-audit --no-fund --prefix web
npm install --no-audit --no-fund --prefix tools/frontend-perf
scripts/setup-mfk.sh
uv sync --all-groups
