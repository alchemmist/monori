#!/usr/bin/env bash
set -euo pipefail
npm install --global npm@11.6.2
npm install --no-audit --no-fund --prefix web
scripts/setup-mfk.sh
uv sync --all-groups
