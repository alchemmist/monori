#!/usr/bin/env bash
set -euo pipefail

access=()
case "${E2E_TARGET:?missing target}" in
pr-beta)
  [[ "${PR:?missing PR}" =~ ^[1-9][0-9]{0,9}$ ]]
  expected="https://monori-pr-$PR.kosm.socrat.alchemmist.xyz"
  ;;
dev)
  expected=https://dev.monori.alchemmist.xyz
  [[ "${DEV_BROWSER_COOKIE:-}" =~ ^[0-9a-f]{64}$ ]] || exit 1
  access=("DEV_BROWSER_COOKIE=$DEV_BROWSER_COOKIE")
  ;;
*) exit 1 ;;
esac
[[ "${E2E_BASE_URL:?missing admitted origin}" == "$expected" ]]
[[ "${SHARD:?missing shard}" =~ ^[12]$ ]]
[[ "${GITHUB_RUN_ID:?missing run}" =~ ^[1-9][0-9]*$ ]]
[[ "${GITHUB_RUN_ATTEMPT:?missing attempt}" =~ ^[1-9][0-9]*$ ]]
cd "${RUNNER_TEMP:?}/browser"
exec env -i "${access[@]}" PATH="$PATH" HOME="$HOME" CI=true E2E_BASE_URL="$expected" \
  E2E_NAMESPACE="$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-$SHARD" \
  node_modules/.bin/playwright test --shard="$SHARD/2" --workers=2 --reporter=list,./e2e-report.mjs --trace=off
