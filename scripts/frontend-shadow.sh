#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export SOURCE_SHA=${GITHUB_SHA:-$(git rev-parse HEAD)}
[[ $SOURCE_SHA == "$(git rev-parse HEAD)" ]]
export COMPUTE_PROFILE=hosted-shadow
export COMPUTE_MACHINE="${RUNNER_OS:-$(uname -s)}-${RUNNER_ARCH:-$(uname -m)}-${ImageVersion:-local}"
export E2E_PORT=127.0.0.1:8078
export PERF_BASE_URL=http://127.0.0.1:8078
export CONTAINER_PLATFORM=linux/amd64
project="perfshadow-${GITHUB_RUN_ID:-$$}-${GITHUB_RUN_ATTEMPT:-1}"
compose=(docker compose --project-name "$project" -f deploy/docker-compose.test.yml)
mkdir -p reports
[[ ! -e reports/frontend-samples.json && ! -e reports/frontend-shadow.json ]]
npm install --no-audit --no-fund --ignore-scripts --prefix tools/frontend-perf
(
    cd tools/frontend-perf
    node --test absolute.test.mjs
    if [[ ${RUNNER_ENVIRONMENT:-} != github-hosted ]]; then
        ./node_modules/.bin/playwright install --with-deps chromium
    fi
    node check-browser.mjs
)
trap '"${compose[@]}" down --volumes --timeout 5' EXIT
"${compose[@]}" up --build --wait --wait-timeout 180
curl --fail --silent --show-error --noproxy '*' --max-time 3 --retry 60 --retry-delay 1 \
    --retry-connrefused --retry-max-time 180 "$PERF_BASE_URL/openapi.json" >/dev/null
(
    cd tools/frontend-perf
    node socrat.mjs hosted.json ../../reports/frontend-samples.json ../../reports/frontend-shadow.json
)
