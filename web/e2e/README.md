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
- Seed through `user.api` (`createGroup`, `createCategory`, `addTransaction`,
  `setBudget`, …) — thin builders over the real endpoints. No mocks; if a
  builder is missing, add one that calls the real API.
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
- Multi-user journeys (like the workbook round-trip) create extra tenants with
  `makeUser(request)` and swap them on the open page with `switchUser`.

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
OFFLINE_SYNC_BROWSER=1 E2E_BASE_URL=http://127.0.0.1:18079 npx playwright test sync-browser
```

Stop the launcher with Ctrl+C. The journey checks narrow desktop Chromium
viewports, keyboard focus, serious and critical axe violations in the picker
and progress dialog, and a reload while the synthetic code prompt is parked.
The weekly and full archive journeys both import today’s purchase. Only
the archive imports the 2019 purchase. The archive journey then enables a
12-hour schedule, checks the dialog with axe and removes the schedule before
it runs. This does not establish real mobile browser or bank compatibility.
