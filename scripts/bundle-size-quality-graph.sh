#!/usr/bin/env bash
set -euo pipefail
uv run --locked --group ci python -m monori.ci.quality_graph.checks.bundle_measurement measure --dist web/dist --output "$RUNNER_TEMP/current-bundle.json"
git worktree add --detach "$RUNNER_TEMP/base-repo" "$BASE"
rm -f "$RUNNER_TEMP/base-repo/web/package-lock.json"
npm install --no-audit --no-fund --prefix "$RUNNER_TEMP/base-repo/web"
if [[ -f "$RUNNER_TEMP/base-repo/mfk/bindings/wasm/Cargo.toml" ]]; then
  make -C "$RUNNER_TEMP/base-repo" mfk-web
fi
npm run build --prefix "$RUNNER_TEMP/base-repo/web"
uv run --locked --group ci python -m monori.ci.quality_graph.checks.bundle_measurement measure --dist "$RUNNER_TEMP/base-repo/web/dist" --output "$RUNNER_TEMP/base-bundle.json"
mkdir -p "$RUNNER_TEMP/bundle-size"
uv run --locked --group ci python -m monori.ci.quality_graph.checks.bundle_measurement compare --base "$RUNNER_TEMP/base-bundle.json" --current "$RUNNER_TEMP/current-bundle.json" --output "$RUNNER_TEMP/bundle-size/report.json" --pr-number "$PR_NUMBER" --head-sha "$HEAD_SHA"
