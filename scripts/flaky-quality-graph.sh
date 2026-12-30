#!/usr/bin/env bash
set -euo pipefail
# Setup already synced the test group. Avoid concurrent environment updates.
export UV_NO_SYNC=1
manifest="$RUNNER_TEMP/flaky-tests-manifest.json"
output="$RUNNER_TEMP/flaky-tests-output"
: >"$output"
uv run --locked python -m monori.ci.lib.flaky_tests --base "$BASE" --manifest "$manifest" --github-output "$output"
if grep -qx 'has_slow=true' "$output"; then
  exec bash scripts/e2e.sh --flaky "$manifest"
fi
exec uv run --locked python -m monori.ci.quality_graph.checks.flaky_tests "$manifest"
