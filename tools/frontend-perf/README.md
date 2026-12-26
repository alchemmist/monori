# Frontend performance gate

The `Frontend performance` workflow compares a pull request with its merge base. It runs both
revisions as isolated production compose stacks on the same GitHub runner, so it does not need a
stored baseline, database, or previous workflow artifact.

Each stack gets a new account populated with the deterministic demo ledger through the real API and
UI. Lighthouse measures Welcome, Login, Budget, Dashboard, Transactions, Accounts, Categories, and
Settings three times with Lighthouse’s simulated desktop profile (desktop UA, Dense 4G, 1× CPU). A browser scenario also measures the
Year-to-Month interaction and navigation from Budget to Transactions and Dashboard. The comparator
uses the median of each group of three runs. The admin page is excluded because the performance
account is intentionally a regular user and cannot access admin-only data.

Thresholds, routes, and scenarios live in `tools/frontend-perf/config.json`. LCP, TBT, Speed Index,
CLS, and SPA navigation use percentage tiers with an absolute noise floor. TTFB is deliberately more
tolerant: it only blocks when it more than doubles with at least 300 ms of growth, or newly enters the
poor band.

SPA timings start with an interactive Budget page (year grid, Month control and no loading cover),
not the read-only startup preview. Cold navigation is measured by Lighthouse. Recollect both sides
when comparing with samples from before this readiness change. The timed interval includes the click,
target visibility and two animation frames. No destination is hovered before timing.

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

## Socrat candidate-only budgets (shadow, not a release gate)

The existing hosted comparison is unchanged. The separate runner measures only one reviewed
candidate build. Start the candidate on `http://127.0.0.1:8000` with an **empty disposable**
SQLite database, synthetic demo data only, and the matching static bundle. The preparation step
registers a temporary user and imports demo transactions. Never target a real account or database.
From this directory, with Node 26 and the dependencies and Playwright Chromium already installed:

```sh
node --test absolute.test.mjs
COMPUTE_PROFILE=mac-shadow COMPUTE_MACHINE=local-dev SOURCE_SHA=$(git rev-parse HEAD) \
  node socrat.mjs budgets.example.json /tmp/monori-sample.json
node calibrate.mjs budgets.example.json /path/to/independent-records/*.json
```

The example is an **uncalibrated** profile seeded from the existing route SLA or metric good
thresholds. It is not a Linux baseline. Use milliseconds for LCP, TBT, Speed Index, server
response time and navigation. CLS is unitless. This is lab telemetry, not field INP or a complete
Core Web Vitals assessment. Each of the eight routes and three SPA scenarios starts with one
sample. If any value reaches 80% of its limit, collect two further samples and compare each
metric's median with its own limit. Equality passes. Missing or invalid metrics, Lighthouse
warnings, runtime errors and unexpected destinations fail the measurement, not the budget.

The process writes diagnostic JSON lines plus a final `SOCRAT_RESULT`. A valid budget failure
returns findings with process exit 0 as required by the Compute protocol. **Do not use the
process exit code alone as a local gate.** Exceptions yield no result and a nonzero exit.
When provided, the record path must be new. No access tokens are included in the record.

Use a new empty database and fresh processes for each of at least 30 runs on the same isolated
Linux machine, revision, browser and dependency image. Store the image digest and CPU topology
with the run records. The calibration tool uses one first sample per scenario per run to avoid
overweighting borderline routes. It outputs descriptive p50, p95 and maximum, not automatically
relaxed thresholds. Review measured variance against product limits, replay known regressions and
run in parallel with the hosted check before adopting a blocking budget. A profile string does
not guarantee physical CPU isolation; verify the node and actual CPU masks separately.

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

| Mode           | Ready | Worker setup | Long tasks |
| -------------- | ----: | -----------: | ---------: |
| Worker, cold   |   937 |           26 |        134 |
| Local, cold    |   964 |            — |        130 |
| Worker, reload |   839 |           14 |         69 |
| Local, reload  |   840 |            — |         68 |

Each worker navigation opened one worker session, sent seven actions and opened
zero main-thread sessions versus two local sessions in fallback. KPI values
matched. Chromium reported 362,050 bytes for the cold main WASM request and 300
for reload and worker requests. This does not show a second full transfer or
prove compiled module reuse. These small samples do not justify a delivery or
scheduling change. Generation replacement, late replies and retry are covered
separately by `web/src/engine/reportWorker.test.ts`.

Do not combine shadow calibration records from before the desktop preset fix with new samples.
The old desktop viewport still used Lighthouse’s default Android user agent and Slow 4G model.
