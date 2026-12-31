# Development

## Tech stack

**Frontend** (`web/`)

- React 19 + Vite 8, with Mantine components and charts.
- [Zustand](https://github.com/pmndrs/zustand) for state, with optimistic updates.
- Budget and analytics projections run in the Rust [finance kernel](https://github.com/alchemmist/monori/blob/main/mfk/README.md).
  `web/src/engine/` adapts its WASM responses for React. Vitest loads the same
  binary as the application, not a second calculator.
- Docked side panels use the shared `web/src/ui/Tab.tsx`. Which tabs are open,
  whether each is collapsed and how wide the user dragged it is persisted to
  `localStorage` by `web/src/ui/tabPersist.ts`, so a reload restores the stack —
  a tab gets that for free and its props must therefore be JSON-serializable
  (pass ids, not objects with callbacks). Any tab can be resized by dragging its
  left edge, between 10% and 90% of the viewport; a double-click on the edge
  restores the width the tab asks for itself.
- Lint with Oxlint, format with Prettier, style-check with Stylelint, test with
  Vitest, mutation-test with Stryker.

**Backend** (`server/`)

- FastAPI on Python 3.12, managed with [`uv`](https://docs.astral.sh/uv/).
- `server/app/main.py` mounts the API routers in `server/app/routers/` and
  serves the built SPA from `server/static` when present.
- SQLite via `sqlite3` (see [schema assembly](data-model.md) and `server/migrations/`) or
  PostgreSQL via `server/app/pg_runtime.py` (see `server/postgres/`).
- Lint/format with Ruff, type-check with mypy, security-scan with bandit +
  semgrep, test with pytest, mutation-test with mutmut.

## Finance kernel toolchain

For native development install Rust 1.100.0 and run `rustup target add wasm32-unknown-unknown`
and `cargo install --locked wasm-bindgen-cli --version 0.2.130`. Run `make mfk-web`
after modifying Rust and before invoking Vitest or Vite directly. The generated
`web/mfk/` directory is ignored. `uv sync --group test` builds the Python extension
from this checkout. `make up` uses container builders instead. Rebuild the dev
images after Rust changes, as hot reload covers only application sources.

For `make mfk-parity` also install Python 3.15 (the `MFK_PYTHON` default is
`python3.15`) and Chromium with `cd web && npx playwright install chromium`.
The target builds a wheel, recreates `target/mfk-env` and launches Chromium.

SQLite and PostgreSQL migration 0037 preserves legacy whole-purchase links with
`part_uid` unset. New split edits must send the returned part `uid` to retain the
allocation. Link a refund using `originalId` and `partUid`; an omitted part cannot
target a split purchase. Reload a stale editor on HTTP 409. Back up the database
before upgrading. Never downgrade with part links present: restore a compatible
backup or explicitly unlink them first. The SQLite downgrade rejects active links.

## Everything runs through `make`

The whole toolchain is exposed as `make` targets, and CI runs those same targets
one-to-one — there is no separate CI script to drift out of sync.

### Run

| Target                  | Does                                                        |
| ----------------------- | ----------------------------------------------------------- |
| `make up` / `make down` | Dev stack in Docker (web on 5173, api on 8077), hot-reload. |
| `make api`              | API only: `uvicorn --reload` on `API_PORT` (default 8077).  |
| `make web`              | Web dev server only, proxying the API.                      |
| `make build`            | `vite build`, then copy `web/dist` into `server/static`.    |

### Format & lint

| Target                | Does                                                                                                                                             |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `make fmt`            | Prettier + Ruff format/fix, and regenerates the schema diagram.                                                                                  |
| `make fmt-check`      | The same, check-only.                                                                                                                            |
| `make triple-quotes`  | Reject changed multiline Python strings whose opening or closing delimiter shares a line with content.                                           |
| `make lint`           | Everything: web (Oxlint), CSS, HTML, server (Ruff), YAML, Markdown, generated docs, GitHub Actions, Dockerfile, shell, and spelling.             |
| `make schema-diagram` | Regenerates the ER diagram in [data-model.md](data-model.md) from the assembled SQLite schema. `make lint` fails if it is stale.                 |
| `make type`           | Strict mypy for all tracked Python plus TypeScript compiler and type-aware Oxlint checks.                                                        |
| `make analyze`        | bandit + semgrep security scans, plus Vulture for Python and Knip for JavaScript/TypeScript dead code.                                           |
| `make audit`          | Dependency + secret scanning (`audit-deps`, `audit-deps-py`, `audit-secrets`).                                                                   |

Quality Graph runs two independent UI checks over production JS/TS in `web/src` on PRs and pushes
to `main`. Run `node ci/quality_graph/checks/shared-controls.mjs select` or replace `select` with
`calendar`. Use `InlineSelect` (`FSelect` for forms) with `multiple`, `searchable`, grouped options
and trigger props. Use `TransactionCalendar` with `type="default"` or `type="range"`; `DateField`
adds editable single-date form input. The checks inspect JSX, imports, common control roles and
named wrappers. They cannot infer the purpose of arbitrary unlabelled buttons or runtime values.

Multiline Python strings keep both triple-quote delimiters on content-free lines:

```python
message = """
Readable multiline content.
"""
```

One-line non-docstring strings use ordinary single or double quotes instead of triple quotes.
Docstrings remain triple-double-quoted under Ruff `D300`, with their delimiters formatted as the
block above. Pull requests run this rule only against added Python lines, using the same
`make triple-quotes BASE=origin/main` target available locally. The custom checker replaces only
Ruff's conflicting `D200` layout rule; all other pydocstyle checks remain enabled.

Pull requests also run a CI-only Python annotation gate. It rejects new uses of
`object` as an annotation, including nested types such as `list[object]`. Use a
specific type, a protocol, or a suitable generic instead. If a boundary truly
requires `object`, a repository administrator can approve that finding by
posting a new pull request comment containing only
one of `/qg ignore object-<finding-id>`, `/qg ignore-file path/to/file.py`, or
`/qg ignore object`. An administrator can remove one approval with
`/qg remove-ignore object-<finding-id>`. The `/quality-graph` spelling is also
accepted.
Approvals are tied to a stable finding fingerprint,
so moving the same suppression to another line preserves the approval; changing
the suppressed code or directive creates a new finding that requires review.
The gate adds a failure label to PRs with active findings and removes it when
all findings are fixed or approved. Finding IDs and file paths in the commands
may be comma-separated.

The Hardcoded color gate scans added lines in CSS-family, HTML, SVG, JavaScript,
TypeScript, JSX, TSX, JSON, Vue, Svelte, and Astro files. It reports three-, four-,
six-, and eight-digit hexadecimal colors; numeric and percentage forms of
`rgb()`, `rgba()`, `hsl()`, `hsla()`, `hwb()`, `lab()`, `lch()`, `oklab()`,
`oklch()`, and `color()`; and the standard CSS named colors. This includes
literals in custom properties, gradients, shadows, attributes, and strings.
Semantic keywords such as `transparent`, `currentColor`, `inherit`, `initial`,
`unset`, and `revert` are allowed, as are color functions made only from CSS
variables. Generated, dependency, fixture, minified, and lock files are excluded.
Color approvals use `/qg ignore color-<finding-id>`, `/qg ignore hardcoded-colors`,
or `/qg ignore-file path/to/file`; color finding IDs are location-sensitive.

### Dead-code analysis

`make analyze` runs Vulture against `server/app` and Knip against the frontend
source, end-to-end tests, and tool configuration files. Vulture uses the
`[tool.vulture]` section in `server/pyproject.toml`. Its `min_confidence = 80`
setting means that `make analyze` reports only findings with at least 80%
confidence; Vulture's 60% heuristic findings are intentionally excluded until
they can be reviewed with an allowlist. Its two ignored names are arguments
required by Playwright-compatible protocol signatures. Knip uses
`web/knip.config.js`: prototype experiments are outside its project globs, and
packages invoked by Makefile/CI or imported from CSS are explicitly excluded
because they are outside the JavaScript module graph.

For a new finding, remove the dead code or add a narrowly scoped, documented
exception only when the symbol is an intentional external entry point.

### Test

The suite is a testing "trophy" — heavy on integration tests that use real
dependencies (a real temp SQLite database, the real FastAPI app), not mocks.

| Target | Does |
| --- | --- |
| `make test` | The whole suite (`t-front` + `t-back` + `t-e2e`). |
| `make t-fast` | CI fast lane: frontend logic/store tests (`.test.ts`), backend unit tests, and CI unit tests without Docker. |
| `make t-medium` | CI medium lane: frontend component tests and backend integration tests. |
| `make t-ci` | CI package tests for the public Quality Graph integration. |
| `make t-ci-unit` | CI package tests without Docker or external services; this replaces the removed legacy fake-GitHub testkit. |
| `make t-slow` | CI slow lane: end-to-end Playwright tests against the real backend and production frontend stack. |
| `make t-front` | Local frontend slice via Vitest. |
| `make t-back` | Local backend slice with unit and integration tests. |
| `make t-e2e` | Local end-to-end slice against the real backend and production frontend stack. |
| `make t-visual` | [Visual regression](https://github.com/alchemmist/monori/blob/main/web/e2e/README.md#visual-regression) on the production stack (advisory). |
| `make docs-links` | Check repository Markdown links, including local anchors, with Lychee. Localhost URLs are the only allowlisted targets because the documented services are intentionally offline during this check. |
| `make coverage` | Coverage as a tree (root → back/front → module → file), via `scripts/coverage-tree.sh`. Fails below **90% statements and lines** in `web/src`. |
| `make coverage-diff BASE=origin/main` | Runs coverage plus a 100% changed-line gate for backend and frontend, comparing total coverage with `coverage-baseline/baseline.json` when available. |
| `make mutation` | Full local mutation sweep: Stryker on `web/src`, then mutmut on `server/app`. CI runs the two cached halves in parallel nightly at 05:00 Moscow time and on manual dispatch. |
| `make mutation-diff` | Diff-scoped gate for changed frontend lines and backend functions. Needs full git history. Example: `BASE=origin/main`, threshold 90%. |

`m-front` and `m-back` are the two halves, and each is incremental: Stryker reuses the verdicts
of its previous run and mutmut reuses `mutants/`, so a re-run costs the changed code rather than
the whole sweep. mutmut re-measures roughly 1200 mutants an hour on 8 workers, which puts a full
backend sweep at 20+ hours on a laptop; `MUTATION_JOBS` scales that with cores. Two helpers cover
the cases where that wall clock is the problem:

- `bash scripts/mutmut-remote.sh` ships the checkout plus `mutants/` to another machine and runs
  the sweep there, so the overnight work happens on a 20-core server instead of a closed laptop.
  `MUTMUT_HOST=user@host` selects the machine; the host needs only `uv`. It refuses to start a
  second sweep on a host that already has one, because mutmut uses a single shared sandbox.
- `uv run python scripts/mutmut_seed_cache.py --from <older-sweep>/mutants` rebuilds
  `mutants/` for the current tree from an older sweep's cache, carrying over only the verdicts
  whose functions hash identically. Use it when files moved and mutmut would otherwise start
  from nothing.

When `make m-back-diff` selects a changed module such as `server/app/db.py`,
the Python mutation baseline still includes `ci/tests/test_wiki.py`.
Its files are shared test inputs, not migration dependencies.
`scripts/mutmut.sh` stages `AGENTS.md`, `docs/README.md` and `docs/wiki/` in
an isolated workspace. The `docs` entry in `pyproject.toml` (`also_copy`)
then copies **that staged subset**, not the checkout's whole documentation tree,
into `mutants/` alongside `AGENTS.md`. Without the entry files,
`test_agent_entry_points` and `test_router_destinations` raise `FileNotFoundError`
before mutation scoring. The latter also checks that required pages exist,
because an absent `wiki/` directory would make its glob silently empty.

Put operator CLI tests in `scripts/tests/`. Both `make pytest-unit` and default
pytest discovery include this directory. `make t-back` runs only `server/tests`.
The release and PostgreSQL suites have separate setup requirements. From the
repository root, exercise the valuation preflight on SQLite, then both currency
commands on a disposable cluster (PostgreSQL server and client binaries on `PATH`):

```sh
uv run --locked --group test python -m pytest -q scripts/tests/test_currency_valuation_preflight.py
bash scripts/pgtests/run.sh scripts/tests/test_legacy_currency_inventory.py \
    scripts/tests/test_currency_valuation_preflight.py -k 'legacy_currency_inventory or currency_valuation_preflight'
```

The Python unit job also runs the intercepted Chromium connector tests: they live in
`server/tests/integration` but do not carry the `integration` marker. To reproduce it,
run `uv run --locked --group test playwright install chromium` and then
`MONORI_TEST_CHROMIUM=1 make pytest-unit`.

Pull requests merge coverage from the unit and integration pytest runs and the two
Vitest runs. The Python and web gates check changed lines independently. The 90%
frontend floors apply to the merged report, including the engine thresholds.
CI tests separately enforce 90% coverage. Main saves the baseline in the Actions
cache; if it is unavailable, the patch and absolute coverage checks still run.
See [Quality Graph routing and generation](https://github.com/alchemmist/monori/blob/main/docs/quality-graph-migration.md).

Link exclusions belong in `.lychee.toml` and must name one intentionally unavailable target class
rather than hide a whole domain or status code.

On relevant changes, the `Flaky test detection` Quality Graph check finds
test definitions added under `server/tests`, `web/src`, and `web/e2e`. Every collected runner case,
including each expanded parameterized case, runs ten times in a fresh process with retries disabled.
Pytest and Vitest share up to four concurrent attempts (limited by CPU count). Playwright
runs one attempt at a time because its processes clean the same output directory.
For a manifest containing Playwright cases, `scripts/e2e.sh --flaky` starts one isolated
Compose stack, waits for the API, installs Chromium and tears down the stack on exit.
The job log reports progress every ten attempts and prints each failure with its test
location, attempt number, status, duration and the tail of the runner output.
When neither `web/src` nor `web/e2e` changed, this job skips npm and the WASM build.
Any failed, timed-out, or crashed attempt is a sticky blocking finding for the current head SHA.
Repository administrators can approve individual findings, all current findings, or one file through
the standard `/qg ignore` controls. This check is intentionally available only as a standalone
Quality Graph action; it has no Make target and does not repeat pre-existing tests.

### The pre-commit hook

Install the repository hook once per checkout:

```bash
make precommit-install
```

The hook runs `make fmt` before each commit and stages formatter changes so
they are included in that commit. Formatting failures stop the commit.

Remove the hook with:

```bash
make precommit-uninstall
```

The hook only manages formatting. Run `make check` separately for the full
local quality gate (`fmt-check` + `lint` + `type` + `analyze` + `t-fast`).

## Typing policy

All tracked Python is checked with `mypy --strict` and Ruff annotation rules.
Do not introduce `Any`, bare collections, untyped public functions, or broad
per-file ignores. When a third-party API is dynamic, accept it at a small
adapter boundary as `object` and narrow it before it reaches application code.

The frontend uses strict TypeScript and type-aware Oxlint. Use `unknown` for
untrusted JSON and narrow it; do not use `any`, `@ts-ignore`, or `@ts-nocheck`.
An `@ts-expect-error` is only acceptable for a documented, specific third-party
typing defect and must be removed when the upstream types are fixed.

CI runs each of these leaf targets as its own separate check, so a red pipeline
points straight at the failing tool.

## Tests

- Backend integration tests use a fixture that spins up a temp SQLite file and a
  FastAPI `TestClient`, split by resource under `server/tests/integration/`; unit
  tests (e.g. the importer) live under `server/tests/unit/`.
- Frontend logic and store unit tests use the `.test.ts` suffix; component
  integration tests rendered in jsdom use `.test.tsx`.
- Coverage is gated: pytest fails under 80% on the backend, and Vitest holds
  `web/src` at 90% statements and lines, with the engine held to the same bar.
- Mutation scores are the real quality check on the test suite; some surviving
  mutants are equivalent (e.g. SQLite's case-insensitive comparisons) and are not
  worth chasing.

## Conventions

- **No code comments** unless a reader genuinely needs one — the code and these
  docs carry the explanation.
- Commit messages are single-line, lowercase, English.
- Feature work starts from an issue; the branch is named after the issue number;
  changes land through a PR.
- Follow the [ready-to-merge skill](https://github.com/alchemmist/monori/blob/main/.agents/skills/ready-to-merge/SKILL.md)
  when opening a PR or addressing feedback. Open as a draft; complete its CI
  and feedback gates before handing it to the code owner for review.

## Preview and release handoff

1. Start in draft, run the focused tests and `make t-e2e` for browser changes.
   For fixture changes follow the [Golden Dataset contract](https://github.com/alchemmist/monori/blob/main/server/fixtures/README.md).
   Update the expected financial results and ownership tests; never regenerate
   a fingerprint just to turn CI green. Resolve review threads, conflicts and
   required `Quality Graph` failures before marking ready.
2. For same-repository ready heads, `Build PR beta image` signals `Monori PR
   beta delivery`. The sticky `PR beta` comment links to the stable Kosm URL.
   The link is **not** a test result. Forks and drafts do not get deployment
   credentials. Never hand a fork checkout to the trusted publisher.
3. Run `gh pr view NUMBER --json headRefOid,mergeable,reviewDecision` and
   `gh pr checks NUMBER --required`. Inspect `Preview E2E (advisory)` on the
   same commit. Follow its run link to both Chromium shards and compare each
   [observation pair](https://github.com/alchemmist/monori/blob/main/docs/release-environments.md#remote-e2e-evidence-contract-not-yet-enforced)
   against the publisher artifact. If a link is missing inspect source,
   build, publish and rollout in that order. On a transient error retry the
   failed delivery jobs only for the current ready head. A new push invalidates
   earlier evidence. Do not reset a reviewer database or use an older green run.
4. Reviewers enforce branch protections and approvals. The preview status is
   advisory during rollout. It cannot replace CI or approve a release. After
   merge the release operator monitors `Quality Graph (release train)` and
   `Release`. Dev and Prestable are **not live gates yet**. Dev is for isolated
   synthetic E2E; Prestable will edit real production data. Escalate rollout
   drift, migration or sync failures to the operator. Do not bypass timers,
   cancel production releases or promote a candidate as part of PR review.

## Offline period connector contract

`server/app/connectors/periods.py` defines the typed `pull(plan, window)` path
alongside legacy `sync(since)`. Bodyless requests use the legacy path; an
explicit period uses the typed runner. Start with the [connector guide](connector-guide.md)
for a runnable fixture and the complete offline test command. No live
credentials are needed to run the reference adapters:

```sh
.venv/bin/pytest -q server/tests/unit/test_sync_periods.py
```

Pass an aware snapshot and source capabilities to `PullPlan.resolve` once.
Custom `SyncPeriod` dates are inclusive in the bank zone. `last_3_months`
means the current month through the snapshot date plus two preceding calendar
months. Only `all_available` opens the start; unsupported sources raise
`UnsupportedPeriodError` rather than silently truncating history. Incremental
planning requires a separate verified baseline, not a calendar preset.

Read `plan.windows()` in order. Range adapters can seek to each bounded window;
newest-first feeds must read through all ties on the first requested day.
Return a `SyncBatch` for the requested window. A private cursor signals unfinished
work and is excluded from serialization. Missing evidence and retention limits
are partial results. A complete open pull needs `history_end`; it does not invent
a finite coverage start. `FixtureConnector` exercises overlapping pages with
synthetic source IDs, not database deduplication or real bank capabilities.

### Offline multi-year history contract

Run `pytest -q server/tests/integration/test_history_contract.py` from a
prepared test environment. The same 72 month ends (2019–2024) drive a
synthetic archive, cursor API, T-Bank CSV and Yandex Pay HTML through local and
private HTTP runners. The expected ledger counts two identical debits and
one credit per day, by source account, date and signed amount. Comparing
only the final balance would miss compensating errors.

To add an adapter, extend the `adapter` fixture and supply its offline
transport in `page`. Check the actual request bounds or work in `_check_read`.
The cursor fixture returns 24 new operations per page and repeats one event
across each boundary. It reads nine pages for the full range and one for the
last week. The CSV deliberately contains extra dates even for short requests. The
newest-first feed uses 108 overlapping three-item views for the full range
and only two for the last week. Stalling on view 65 withholds the unfinished
day. Resuming the committed partial result replays its receipt; a fresh read
imports the remaining events. Neither pilot earns coverage from these fixtures.

Only the synthetic archive can prove `history_end` on an open private pull.
That evidence alone cannot create interval coverage. To support the opt-in
public `all_available` mode, declare `archive_boundary=True` only for a
`verified_end` source that fits in one bounded response. Return a `SyncBatch`
with the unchanged open window, `evidence="history_end"` and `archive_start`
from authoritative source metadata, even for an empty archive. Never derive
this date from the first operation, a rolling retention limit or the last
visible page. The API validates rows against this finite boundary and commits
the observation with the receipt. `BoundedArchive` exercises different starts
for two sources and a challenge on the second. Adapters requiring finite
stream steps or bounded range windows cannot resolve an open request.
Deploy matching private workers before enabling the API flag. The optional
capability and boundary fields are omitted on existing non-archive adapters.

### Streaming a replayable newest-first feed

Only declare `stream_days` when the adapter can replay from the top and
isolate whole bank-local days. Implement `pull(plan, window)` for the first
window and `pull_next(plan)` on the same live instance for older windows.
Keep unfinished boundary rows in the adapter until all ties are resolved.
Never return a page fragment as a complete window. The worker waits for the
API to commit the previous receipt before calling `pull_next`. A new worker
receives `pull` for the first window without a receipt, not a saved browser
cursor. `resume_pull` must honor the active window if authentication pauses.

See `server/tests/integration/test_sync_stream.py` for the synthetic connector,
ACK replay, replacement, cancellation, expiry and crash boundaries. The opt-in
stream path requires `MONORI_SYNC_STREAMS=1`, not `MONORI_SYNC_WINDOWS`.

### Verified sync intervals (revision 0024)

A finite manual pull writes one `sync_coverage` observation against the
**source** import batch, even when every transaction goes to another account.
Its dates, evidence and original snapshot are committed with all routed batches.
Confirmed empty periods count; partial results, legacy syncs and old transaction
dates do not. Re-fetching a range creates a separate observation, not a new
verification date for the whole union. Removing the source batch, unlinking or
changing the source account, or replacing credentials invalidates its coverage.
The migration does not backfill or start a sync. Disabling manual periods leaves
stored observations and transactions intact.

`sync_coverage.gaps` subtracts observations from a finite horizon. `refresh`
starts from its continuous prefix with a positive safety overlap, not the latest
isolated observation. With no verified prefix it returns no automatic plan.
The opt-in refresh API uses both functions. It does not enable a scheduler
or change the default sync action.

### Manual delivery receipts (revision 0025)

The private protocol delivers one window per source attempt. The attempt UUID
is stable through challenges and identifies one `sync_receipts` entry. Its
summary and `sync_receipt_batches` links commit with the ledger and coverage.
Redelivery to the same active attempt returns the saved counters and batch IDs.
The receipt does not contain raw statement rows, credentials or session data.
A new unkeyed HTTP sync starts a new attempt and re-reads the source.

Manual windows route before comparing multiplicity. On each destination match
exact rows first, then normalized same-day rows. Only prior deliveries of the
same source can match across a changed card route. Unattributed legacy rows
can match on their own destination only. Each stored occurrence discounts at
most one incoming row; the ledger hash is still computed but not discounted a
second time. Legacy imports keep their previous behavior and hash index.

Without a stable transaction ID, one copy in each of two incomplete pages is
ambiguous. Never commit such pages independently: re-read the entire day.

### Source binding generations (revision 0026)

Before a manual pull the API assigns each linked source an opaque generation
in `sync_sources` under the database write lock, then releases the lock before
browser work. Changing a source account reference, owner, connection or
credentials invalidates its generation even if the original values are later
restored. No-op edits preserve it. Manual challenges and writes must still
match the frozen generations, account list and card routing. A stale delivery
gets HTTP 409; start a fresh sync instead of resubmitting its challenge.

New receipts include the generation for internal delivery replay. Pre-0026
receipts retain their counts but have no generation. Generations fence active
attempts, not ledger identity: relinking the same source does not by itself
cause previously imported purchases to be inserted again. This is not a
cross-process lease or a restart checkpoint. Keep the single-API pilot limit.

### Keyed finite sync retries (revision 0027)

Before browser I/O, `sync_requests` stores the client's UUIDv4 key with the
validated period, frozen plan, per-source attempt IDs and a digest of ordered
source generations and card routing. Only committed receipts advance a retry.
The final source transaction also updates connection status, so replaying a
completed request need not overwrite a newer connection status. The request
record does not contain login prompts, answers, cookies or operation rows.
Records are scoped by owner and connection and cascade on deletion. No timed
pruning or automatic background retry is enabled. Keys are not credentials.

The pilot recovers whole source windows only. An explicit retry with the same
key can reopen an unfinished source after interruption or cancellation; a
new key always starts a new read. No active browser or OTP survives a restart.

### Coverage-based planning

`MONORI_VERIFIED_REFRESH=1` permits explicit refresh and gap requests under
the manual period gate. `sync_coverage.history` joins observations to source
receipts on the current generation. It anchors refresh at the start of the
first committed verified window ending on its bank-local snapshot day. Neither
an isolated historical import nor a newer disconnected interval changes the
anchor. A verified empty statement counts. Pre-generation observations do not
establish a baseline. No real pilot currently certifies completeness.

Each request freezes one UTC snapshot and resolves a separate window per
linked account. Keyed requests load the saved plan before looking up new
coverage. Revision 0027 records without per-account windows keep their shared
window. Each refresh or gap request gets at most one window per source; the earliest gap is
bounded by the source limit. After a partial result inspect the source before
retrying: a new request may select the same gap. Never loop automatically.

### Offline cursor API example

`server/tests/cursor_bank.py` implements a finite period adapter without
browser automation or network access. Only the test fixture registers it.
Run `server/tests/integration/test_cursor_bank.py` to exercise the real
manual import and incremental refresh through local and HTTP workers.

- `selection="cursor"` describes how the adapter reads a statement.
  `resume="replay"` means a failed attempt restarts at page one. Neither
  the UI nor the journal needs a provider cursor.
- The synthetic provider ties pages to one account, period and export ID.
  Overlapping event IDs must agree; different IDs with identical purchases
  both count. This is page reconciliation, not permanent ledger identity.
- Only explicit completion without a successor yields a `SyncBatch`.
  A repeated cursor, missing proof, changed scope or more than 32 pages of
  up to 250 events fails the whole attempt. No prefix becomes coverage.
- The example rotates a synthetic session counter on each page. The next
  incremental request receives the committed session. A loop on page two
  saves neither a session nor a receipt. A keyed replay reads no pages.

This is not OAuth or a production API integration. A real provider still
needs consent and scope review, revocation handling, encrypted token storage
and recovery when a rotated token becomes invalid before local commit.
Browser pilots do not establish official API support. Scheduling alone does
not satisfy the live-provider milestone of #38.

### Temporary provider failures

Use `TemporaryReadError(retry_after=seconds)` only for an idempotent read
that the provider explicitly rejected without changing login, token or
cursor state. A documented rate limit on such an endpoint is an example.
Use an integer minimum from 0 to 86400 seconds; if the provider requires
more time, stop instead of shortening its delay. Do not classify by error
text or treat every HTTP 429 or 503 as safe. Never use this signal for
sign-in, token rotation, challenge answers or ambiguous network failures.

The private v2 `temporary_read` reply includes the attempt ID and a strict
`retry_after`, with no checkpoint, session, rows, message or challenge.
An incompatible worker or invalid payload fails closed. Manual calls still
fail once. Scheduled retries reuse the frozen plan and skip already committed
sources. The failure journal and retry budget commit together under the
current lease. A partial source, stream or checkpoint prevents rearming.

### Preview browser layers and publish latency

The main-only browser-base workflow builds the pinned Linux/amd64 runtime once per
`deploy/beta/Dockerfile.browsers` hash. It stores it in the private Harbor beta
project and advertises the identical digest in GHCR. When the Playwright lock or
runtime changes, update the browser recipe and wait for that workflow to finish.
A failed bootstrap can be resumed on main via **Publish trusted Monori beta browser base**.
Enable the optimized path with the repository variable `MONORI_BETA_BROWSER_FAST_PATH=1`
only after bootstrap succeeds. Set it to `0` to roll back without deleting previews.
The build reads GHCR only, verifies the OCI base digest and layer prefix, then runs
both browsers and the PostgreSQL smoke checks against the image to be published.
PR builds never receive a Harbor credential. Older heads without the Bake recipe
retain their original build. Production images are unaffected.

The publisher mounts base blobs into the per-PR repository, without proxying their
bodies through the runner. HTTP 201 means mounted, HEAD 200 means already present;
HTTP 202 is not success. The publisher stops instead of uploading the base again.
For two ordinary eligible PRs using the same recipe, compare their build outputs,
`Mounted browser base` digests, reused byte counts and registry import timestamps.
Verify both public revisions. For a stalled import correlate UTC start/end, PR,
registry request ID, upload UUID, HTTP method/status and the publisher user agent
`monori-beta/run-<run_id>.<attempt>` across registry and ingress;
compare bytes received with the expected request length before changing timeouts.
Never paste Authorization headers, upload state URLs or robot credentials into logs.

## Android builds

Use [Android release tooling](https://github.com/alchemmist/monori/blob/main/android/RELEASE.md) in a dedicated checkout. `make android-check` installs both npm locks and builds the shared WASM and frontend. `make android-release-dry-run` uses temporary keys only; `make android-smoke` requires a disposable AOSP emulator. No release dispatch is needed.
