#!/usr/bin/env bash
set -euo pipefail

# Only trusted workflow sources. Do not copy credentials, caches or node_modules.
browser=${RUNNER_TEMP:?}/browser
mkdir "$browser"
cp scripts/e2e-report.mjs "$browser/"
cp -R web/e2e web/src web/playwright.config.ts "$browser/"
jq -e '{private:true, type:"module", dependencies:{
  "@playwright/test": .devDependencies["@playwright/test"],
  "@axe-core/playwright": .devDependencies["@axe-core/playwright"],
  "playwright-core": .devDependencies["playwright-core"],
  zod: .dependencies.zod
}} | select(.dependencies | all(type == "string"))' web/package.json >"$browser/package.json"
npm install --prefix "$browser" --prefer-offline --ignore-scripts --no-audit --no-fund
"$browser/node_modules/.bin/playwright" install --only-shell chromium
