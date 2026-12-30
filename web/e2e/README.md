# e2e — the cap of the testing trophy

Real, mock-free end-to-end tests: Playwright drives the **production web
build** (nginx) against the **real API** and a **throwaway database**, all
inside an isolated compose stack (`deploy/docker-compose.test.yml`). Nothing
here touches the dev database or dev servers.

## Run it

```sh
make t-e2e          # brings the stack up, runs the suite, tears it down
make t-e2e-ui       # playwright's interactive ui: run tests on click, time-travel steps
```

CI runs the exact same target. To iterate on specs without rebuilding the
stack every time, keep it running yourself:

```sh
docker compose -f deploy/docker-compose.test.yml -p monori-e2e up --build -d
cd web && npx playwright test              # E2E_BASE_URL defaults to :8078
npx playwright test --ui                   # or headed/interactive
docker compose -f deploy/docker-compose.test.yml -p monori-e2e down -v
```

## Writing a spec

- Import `test` from `./fixtures/fixtures.js`, not from `@playwright/test`.
  The `user` fixture registers a **fresh user through the real signup API**
  for every test — that per-tenant isolation is what lets tests run in
  parallel and in any order against one shared stack. Never reuse another
  test's data.
- Use `test` from `./fixtures/household.js` for an existing ledger, or
  `scenario("goal")` with the `prepared` fixture for a focused starting state.
  Add a new named case to `server/fixtures/focused.py` instead of writing setup
  through a browser API. Keep UI actions and postcondition reads in the spec.
- Start with `openApp(page, user)`: it pins the browser clock to `FIXED_NOW`
  (2026-06-15) and logs in programmatically by dropping the real token into
  `localStorage`. Only `auth.spec.js` drives the login form itself.
- Use `gotoSection` and `reloadCurrentPage` for in-app navigation and reloads;
  they assert the resulting URL. Auth journeys that navigate directly must use
  `expectPath` after every transition.
- Express all seeded dates relative to `FIXED_NOW`/`YEAR`/`MONTH` so specs
  stay deterministic across month and year rollover.
- Keep the cap small: a handful of critical journeys. Exhaustive coverage
  belongs in the engine unit tests and backend integration tests.
- The workbook round-trip claims a separate `destination` copy before
  switching users with `switchUser`. Never reset or share the source ledger.

`fixtures/template-workbook.xlsx` is a miniature of the live YNAB-like
template the migration importer targets; regenerate it (and its importer
self-check) with `cd server && uv run python ../scripts/make-e2e-workbook.py`.

## Offline bank sync journey

`sync-browser.spec.ts` uses a separate local test server, not the normal
compose stack. It runs the production web build and the real API with one
synthetic bank. The launcher clears inherited `MONORI_*` settings, uses a
temporary SQLite database and binds only to loopback. No bank account or
external sync worker is required. From the repository root:

```sh
(cd web && npm run build)
uv run --locked python server/tests/sync_browser.py
```

In another terminal, with Playwright Chromium installed:

```sh
cd web
E2E_HOUSEHOLDS="$E2E_HOUSEHOLDS" OFFLINE_SYNC_BROWSER=1 E2E_BASE_URL=http://127.0.0.1:18079 npx playwright test sync-browser
```

Stop the launcher with Ctrl+C. The journey checks narrow desktop Chromium
viewports, keyboard focus, serious and critical axe violations in the picker
and progress tab, and a reload while the synthetic code prompt is parked.
The weekly and full archive journeys both import today’s purchase. Only
the archive imports the 2019 purchase. The archive journey then enables a
12-hour schedule, checks the tab with axe and removes the schedule before
it runs. This does not establish real mobile browser or bank compatibility.

## Visual regression

Run `npm install --prefix web` after checkout or dependency changes. From the
repository root, with Docker and Compose available:

```sh
make t-visual         # compare only; a missing baseline fails too
make t-visual-update  # explicitly write missing or changed baselines
make t-visual         # verify again against a fresh database
```

The `visual-regression` Quality Graph node is **advisory** on browser changes.
Keep it non-blocking until repeated clean runs on unchanged UI establish a
stable baseline and the team agrees to require diff review. The command still
returns a failure for mismatches. CI reports them via JUnit without failing
the workflow. Behavioral specs remain responsible for
business rules and persistence; `*.visual.ts` runs only under the visual config.

The runner shares the frontend container's network namespace for a stable
localhost origin. The host health probe uses port 8079 by default (8078 for
behavioral tests). Override it with `E2E_PORT`. CI renders on Linux ARM64. Use that architecture for updates;
other architectures may rasterize differently. Keep the Playwright image in
`scripts/e2e.sh` and `@playwright/test` at the same exact version. Review font
or browser upgrades separately from UI changes.

To add a state, extend `visual/screens.visual.ts` with fixed API data, wait for
the meaningful content (not a timeout), and call `capture` with a unique name.
Both themes run automatically. Only mask inherently variable fields such as the
throwaway user's email and join date. Do not mask the component under test.

On failure download the `visual-regression-<attempt>` artifact. Compare the
expected, actual and diff PNGs in `test-results` or open the HTML report.
Check spacing, clipping, chart labels and contrast in both themes. If the
change was unintended, fix the UI or unstable setup, not the baseline. For
intentional edits, run the update target, inspect `git diff --stat` and the
changed images under `web/e2e/visual/baselines`, and commit only the reviewed
images alongside the change. Never regenerate in CI.

## Deployed PR previews

The trusted delivery workflow runs the same behavioral specs in two shards after
Kosm publishes the ready PR head. Browser code is taken from the listener on
`main`, not a PR-controlled script. Each worker uses the HTTPS API to register
fresh synthetic users. Never point the suite at Prestable or Production.
The preview link means the application is available. Look for **Preview E2E
(advisory)** on the current commit for the test result. Open its run for the
shard logs and before/after observations. The offline connector tests still
require the local synthetic bank. See [rollout evidence](../../docs/release-environments.md).

## Prepared household (private PostgreSQL)

Run `make t-household` with `uv`, local PostgreSQL server tools, the web dependencies,
WASM toolchain and Playwright Chromium installed. To use an already built production
`web/dist`, run `bash scripts/pgtests/run.sh --browser`. Use `--workers=1`, `--grep`
or `--repeat-each=2` after `--browser` as usual. For example:

```sh
E2E_COPIES=36 bash scripts/pgtests/run.sh --browser --repeat-each=2 --retries=0
```

This is an explicit suite, not a fallback for a missing development deployment.
`*.household.ts` cases run via `playwright.household.config.ts`; `*.spec.ts`
continues to run against ordinary dev/preview servers. Use [live `/demo`](../../server/fixtures/README.md#live-demo-accounts) for reports, filters and session-scoped edits on writable targets, a fresh PostgreSQL household for authenticated writes on historical data,
and an empty registration for registration, onboarding and empty-state contracts.
The small authenticated budget refresh regression still checks exact HTTP calls
and a second writer. Moving that test to `/demo` would remove its subject.

Python provisions the copies on a **fresh** migrated, socket-only cluster before
Chromium starts. The harness binds the app to a free loopback port and passes
Playwright a minimal environment, never the database URL, password for a shared
reviewer or the cluster path. Every test attempt atomically claims and deletes a
separate private credential file, signs in through the usual token endpoint and
receives only a token and named transaction handles. No registration, ledger setup
requests or per-test resets. Provision at least `tests × repeats × (1 + retries)`
copies (default 36, maximum 64). Pool exhaustion, foreign origins, stale story
digests and unsafe directory modes fail the suite. Never publish the directory or
turn on token-bearing traces. The runner removes the app, cluster and pool on exit.

Each focused scenario has its own pool (`E2E_ATTEMPTS=2` by default, four
independent filter cases per attempt). Use `E2E_ATTEMPTS=4` for two repeats
with one retry. Small scenarios deliberately do not include the full ledger:

| Prepared cases                             | Why the initial state matters                                                                |
| ------------------------------------------ | -------------------------------------------------------------------------------------------- |
| unused, activity, opening                  | No other funding can mask a change to available money.                                       |
| goal, chart                                | Fixed deadlines and chart extremes are specific boundary conditions.                         |
| split, refund                              | Exact part sums, dates and competing category destinations drive the UI assertions.          |
| keywords, rule-history, rule-selection     | Two competing keywords, undo history and partial application need distinguishable merchants. |
| statement, workbook, destination, template | Known duplicates, foreign currency and independent mappings test actual import behavior.     |
| filters, bounds                            | The amount slider needs precise extrema and a distinct zero boundary.                        |

An authorized operator inside a validated Kosm PR pod can instead run
`MONORI_FOCUSED_COPIES=2 python -m monori.server.fixtures.browser DIRECTORY ORIGIN COUNT`. The directory
must not exist; the origin must belong to this exact PR. Transfer that temporary
pool privately to one trusted runner per shard and set `E2E_HOUSEHOLDS` and
`E2E_BASE_URL` for the same config. From `web/`, run
`npx playwright test --config playwright.household.config.ts --project=chromium`
(add `--shard=1/2` or `--shard=2/2` when using two independent pools).
The local launcher runs both `chromium` and `chromium-private-history`; the
latter requires the socket-only historical transformations, never a remote pool.
Do not send credentials to untrusted PR code, logs or
artifacts. No public seed API exists. Named browser users remain disposable with
the PR database. The default remote shards do not provision this pool.

`make fixtures-check` is the local equivalent of the **Fixture Contract** CI
job. It runs the story and PostgreSQL contracts (including a byte comparison
of `web/src/demo/household.json`), builds production WASM and web assets, then
runs the private suite. The two pagination tests formerly in `tx-reload-scroll.spec.ts`
now use these real accounts. The delay gate pauses one response without
substituting any rows. To run just those two cases after a production build:

```sh
bash scripts/pgtests/run.sh --browser history.household -g 'ledger rows|ledger bottom'
```

### Historical transfer matrix (#820)

`visibility.household.ts` uses four additional isolated pools, two copies each
(one initial attempt plus one retry). They are created only on the private local
PostgreSQL target. Never mutate the PR preview or public artifact to reproduce
these states. The June ATM pair transfers 1,000 RUB from Everyday card to Wallet.
The visible debit reduces the card balance, the visible credit raises the wallet
balance, neither is ordinary spending, and the grocery category remains unchanged.
The dashboard excludes the unassigned 321 RUB flower debit from accepted balances.
For all four visibility combinations check both dashboard and budget after a hard
reload. For each, the PostgreSQL suite independently checks snapshot membership,
management rows, the ledger revision and strict native packet validation. Restoring
a filtered pair to a partial set of legs must yield `missing_leg`, never a silent fix.

## Setup write review

`make fixtures-check` runs `node web/e2e/contract/setup.ts` before provisioning.
The TypeScript AST inventory covers spec and helper sources under `web/e2e`, not
comments or assertions on network events. The reviewed `contract/writes.json`
permits only auth harness internals and actual test stimuli
(such as a concurrent mutation after warming the OPFS cache). A site is identified
by source path, enclosing test or helper, and printed call. Duplicates, moved or
changed writes, stale exceptions and missing rationale fail. Removing old setup
also requires removing its entry. Never regenerate the baseline in CI.

Legacy setup exceptions are rejected. For a new test, prefer `household` with named handles or a genuine empty state.
For a real second-client write, explain the precondition, the operation under
test and the assertion in review. Inspect `inventory(file, source)` from the
checker module to identify the individual call. Do not copy a file-wide waiver.
This check is not interprocedural: input values stored in other variables, new
indirect wrappers, dynamically imported modules and the purpose of an action
still require review. Include the capability → scenario → expected outcome in
the PR description, or explain why a fixture change is not applicable.

### Offline-only launchers

The visual Compose and fake-bank sync launchers use `server/fixtures/offline.py`
against dedicated empty SQLite databases. They never accept an existing ledger or
PostgreSQL connection. For the keyboard challenge, start
`uv run --locked --group test python server/tests/sync_browser.py` after building
`web/dist`. Export the `E2E_HOUSEHOLDS` directory printed by that process in a
second local shell and run the offline sync command above. Stop the local
server to discard its copies. The visual launcher passes its credentials in a
private bind mount and cleans it up on exit; never publish that directory.

### Household declarations

In `*.household.ts`, import `test` or `scenario` directly from
`./fixtures/household.js`. Destructure `household` in a full-story test or
`prepared` in a `scenario("goal")(...)` callback. Use literal keys for focused
cases and second-ledger claims. Add the reason for a new focused case to
`server/fixtures/focused.json` and the matching builder to `focused.py`.
The contract checks declarations before launching Chromium. The registry is
used for type checking only in Playwright; remote shards need no backend files.
