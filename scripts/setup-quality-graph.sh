#!/usr/bin/env bash
set -euo pipefail
# Backend-only flaky checks never invoke Node or the WASM build.
if [[ ${QG_NODE_ID:-} == flaky-tests && -n ${QG_BASE_SHA:-${BASE:-}} ]] &&
  git diff --quiet --no-ext-diff "${QG_BASE_SHA:-$BASE}...HEAD" -- web/src web/e2e; then
  uv sync --locked --group ci --group test
  exit 0
fi
npm install --global npm@11.6.2
npm install --no-audit --no-fund --prefix web
scripts/setup-mfk.sh
uv sync --all-groups
