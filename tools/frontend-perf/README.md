# Frontend performance gate

The `Frontend performance` workflow compares a pull request with its merge base. It runs both
revisions as isolated production compose stacks on the same GitHub runner, so it does not need a
stored baseline, database, or previous workflow artifact.

Each stack gets a new account populated with the deterministic demo ledger through the real API and
UI. Lighthouse measures Welcome, Login, Budget, Dashboard, Transactions, Accounts, Categories, and
Settings three times with a simulated desktop profile. A browser scenario also measures the
Year-to-Month interaction and navigation from Budget to Transactions and Dashboard. The comparator
uses the median of each group of three runs. The admin page is excluded because the performance
account is intentionally a regular user and cannot access admin-only data.

Thresholds, routes, and scenarios live in `tools/frontend-perf/config.json`. LCP, TBT, Speed Index,
CLS, and SPA navigation use percentage tiers with an absolute noise floor. TTFB is deliberately more
tolerant: it only blocks when it more than doubles with at least 300 ms of growth, or newly enters the
poor band.

The workflow summary always contains the complete comparison. Regressions also create one sticky PR
comment, which is updated after every push and removed after all regressions are fixed. Raw Lighthouse
and navigation reports remain attached to the workflow run for seven days.

## Run locally

Install the project dependencies and Playwright Chromium, then compare the current branch:

```console
make install
cd tools/frontend-perf && npx playwright install chromium && cd ../..
make perf-front-diff BASE=origin/main
```

Docker Compose is required. Reports are written to `reports/frontend-perf` by default. A Critical
verdict exits non-zero; None, Info, and Significant verdicts pass.

## Dashboard worker diagnostic

Use an isolated stack serving a production build and an unchanged demo account.
After running `prepare.mjs`, reuse its private token file and `PERF_BASE_URL`:

```sh
node reports.mjs TOKEN_FILE
```

This opt-in Chromium probe alternates worker and forced local execution over
three pairs. Cold means a new browser context, warm means a reload in that
context. It compares all rendered KPI values without logging them. The probe
requires streaming WASM and the production report worker filename. It wraps
main-thread session constructors, not the browser's internal WASM compiler.
`opens` and `actions` count worker requests; `workerReadyMs` ends at the basis
reply. `readyMs` ends two frames after the dashboard header and first KPI are
visible, not after every chart. `longTasks` lists observed main-thread task
durations in ms through that point. `wasm` and `workerWasm` are Resource Timing
transfer sizes in bytes, including estimated headers, not decoded sizes.

Local Vite preview, FastAPI and SQLite, 1,744 demo transactions on macOS ARM64.
Medians in ms (sum long tasks within each navigation before taking the median):

| Mode | Ready | Worker setup | Long tasks |
| --- | ---: | ---: | ---: |
| Worker, cold | 937 | 26 | 134 |
| Local, cold | 964 | — | 130 |
| Worker, reload | 839 | 14 | 69 |
| Local, reload | 840 | — | 68 |

Each worker navigation opened one worker session, sent seven actions and opened
zero main-thread sessions versus two local sessions in fallback. KPI values
matched. Chromium reported 362,050 bytes for the cold main WASM request and 300
for reload and worker requests. This does not show a second full transfer or
prove compiled module reuse. These small samples do not justify a delivery or
scheduling change. Generation replacement, late replies and retry are covered
separately by `web/src/engine/reportWorker.test.ts`.
