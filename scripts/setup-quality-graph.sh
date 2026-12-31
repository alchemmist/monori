#!/usr/bin/env bash
set -euo pipefail
# Mirror eligible_test_path; a diff error must fall through to full setup.
if [[ ${QG_NODE_ID:-} == flaky-tests && -n ${QG_BASE_SHA:-${BASE:-}} ]] &&
  git diff --quiet --no-ext-diff "${QG_BASE_SHA:-$BASE}...HEAD" -- \
    ':(icase)web/src/*.test.ts' ':(icase)web/src/*.test.tsx' \
    ':(icase)web/e2e/*.spec.ts' ':(icase)web/e2e/*.spec.tsx'; then
  uv sync --locked --group ci --group test
  exit 0
fi
[[ $(npm --version) == 11.6.2 ]] || npm install --global npm@11.6.2
npm install --no-audit --no-fund --prefix web
scripts/setup-mfk.sh
uv sync --all-groups
