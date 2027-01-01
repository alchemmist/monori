# Quality Graph migration

Issue 424 migrates CI orchestration to `qg.yaml`. The generated
workflows and `.quality-graph/manifest.json` are committed build artifacts and
must not be edited by hand.

## Selective checks (issue 745)

Read the graph from left to right. This sketch groups related tools and omits
secondary dependencies. The executable graph is in `qg.yaml`.

```mermaid
flowchart LR
    root[Validate graph] --> src{Sources?} & fmt{Formatting?} & infra{Infrastructure?}
    infra --> ci[CI tests] & lint[Shell / Docker / workflows]
    src --> service{Service?} --> db{Database?}
    db --> sqlite[SQLite schema] --> diagram[Schema diagram]
    db --> migrations[Alembic] & pg[PostgreSQL / grants]
    sqlite --> sql[SQLFluff]
    pg --> pgsql[SQLFluff PostgreSQL]
    sqlite & migrations & pg --> pgtest[Postgres finance]
    src --> python{Python?} --> ruff[Ruff] --> static[Bandit / Vulture]
    static & sqlite & migrations & service --> suite{Backend suite?}
    suite --> unit[pytest unit] & integration[pytest integration]
    unit & integration --> runtime{App / common code?} --> pc[Python coverage]
    src --> native{Native?} --> rust[Rustfmt / Clippy] --> cargo[Cargo tests] --> core{Kernel?}
    native --> py[Python binding] & wasm[WASM binding] & cli[CLI / scenarios]
    core & py --> suite
    core & cli --> replay[Replay]
    replay & py & wasm --> parity[Cross-runtime parity]
    fmt --> pretty[Prettier] --> web{Web?}
    web --> styles[Styles and colors] & code[ESLint / Oxlint / Knip]
    core & wasm & web --> artifact[WebAssembly]
    styles & artifact & code --> vitest{Web suite?} --> vu[Vitest unit] & vc[Vitest components]
    vu & vc --> wr{Web code?} --> wc[Web coverage]
    unit & integration & vu & vc --> browser{Browser inputs?}
    browser -->|yes| slow[Playwright]
    slow --> delivery{Web build?} --> build[Build] --> bundle[Bundle size]
    slow --> tests{Test files?} --> flaky[Flaky tests]
    slow --> perf{Performance inputs?} --> measure[Performance]
    browser -->|no| delivery & tests & perf
```

The arrows show dependencies, not unconditional execution. Each domain has
its own inputs. Mixed diffs activate the union of the relevant routes.

| Change | Why the route differs |
| --- | --- |
| `server/app/`, `common/` | Server tests, PostgreSQL, coverage, browser stacks. CI also imports `common`. |
| `server/tests/` | Run both pytest commands: the `integration` marker does not follow directory boundaries. Test-only diffs do not mutate application code. |
| `server/schema.sql` and `server/schema/` | SQLite SQLFluff, diagram consistency, migration-chain unit tests, server, PostgreSQL transfer and browser stacks. |
| `server/migrations/` | Python checks and database consumers; not SQL text lint. |
| `server/postgres/` including grants | PostgreSQL dialect and disposable PostgreSQL cluster. The browser stack uses SQLite. |
| `kernel/` and workspace Cargo inputs | Rust checks, CLI replay, Python and WASM consumers, comparison and parity. |
| `mfk/bindings/` | Check Rust and parity, then the consumers of the changed binding. A Python binding can affect the real browser API without rebuilding the web assets. |
| `mfk/tests/` | SMT proofs, comparison against the legacy fixture, CLI replay and parity have separate inputs. Cargo tests embed the snapshot fixture. |
| `web/e2e/`, `tools/frontend-perf/` | Test harness changes do not imply a production code change. The two browser harnesses are independently selectable. |
| `docs/` | Top-level Markdown is bundled by Vite. `data-model.md` also checks the schema diagram. An ordinary project README is not bundled. |
| CI and infrastructure | Lint the relevant files and run CI tests for their inputs. Graph definitions, common setup and workspace configuration request every check. |

CSS under `web/src/` has its own path through Stylelint and design checks.
Both Vitest suites read stylesheet files directly (`theme.test.ts`,
`YearGrid.layout.test.ts`, `truncation.test.tsx`). The web suite decision joins the active branches
using `join: active` and still requires the WASM artifact on either route.
Playwright, performance, the build and bundle checks remain downstream.
The coverage gate targets TypeScript, not CSS. A mixed diff
activates each relevant branch; there is no global CSS-only early exit.
A new file type under `web/src/` must be classified in `web-code-changed`,
`stylesheet-changed` or `web-assets-changed` before workflow validation can pass. Each npm audit
tracks its own dependency inputs, plus shared configuration. Main still runs
all checks.

`workflow-graph` is the only entry. Decisions sit at the stage that needs
them. When the browser decision is false, its bypass still reaches the build
and flaky-test decisions. When true, those decisions wait for Playwright.
For example, a backend test alone can reach flaky discovery without a browser
run. A failed Playwright run cannot take the bypass.

Quality Graph 0.2.26 evaluates PR pathspec conditions in a single `qg_paths` job
instead of allocating a runner for each decision. A check with multiple
alternative triggers uses `join: active`.
Artifact consumers require every producer to succeed. A change to `Makefile`,
`qg.yaml`, shared setup scripts or the workspace Python configuration selects the
full graph. A README change does not compile Rust. Top-level Markdown files
under `docs/` do affect the frontend: Vite embeds them via `web/src/content.ts`.
Changes under `mobile/` select `ci-unit` through `infra-changed` and
`ci-changed` to check the release handoff alongside the Android verification workflow.
The workflow validation job rejects tracked files without any matching route.

The hybrid publisher refreshes the same PR comment on workflow completion,
every five minutes, or on manual dispatch. The dashboard follows the current
revision's plan, not the last commit in isolation. Until routing is known it
may show “Determining checks…”. Selected checks remain visible when blocked;
inactive branches and internal decisions do not appear in the table.

The `browser-changed` decision covers production and browser harness inputs.
Backend unit tests and unrelated JSON changes do not start Playwright or the
performance comparison. Kernel changes still trigger both. `test-files-changed`
selects flaky discovery for pytest, Vitest and Playwright test paths. Shared setup
changes still select all checks. Routing tests use Git pathspecs in a temporary
repository and include mixed changes.

Regenerate from the repository root:

```sh
uv lock --check
uv run --locked --group quality-graph python scripts/release/render.py --write
uv run --locked --group quality-graph python scripts/release/render.py
python3 scripts/check_quality_paths.py
```

Define shared operations once. `review` uses
`dags.quality` with selective routing. `release` uses `dags.production` with full
selection. Neither graph runs Python or web mutation tests.
`mutation-full.yaml` runs both full suites nightly at 23:00 UTC and on manual dispatch.
After graph validation, main checks wait only for artifact producers.
For example, `build` needs WebAssembly but does not wait for Playwright. The
release handoff tests enforce this exception and the remaining dependencies. Full selection
does not rewrite commands: comparisons use the PR base or `QG_BASE_SHA` on the train.

The release-only `coverage-full` waits for both coverage gates and saves the baseline
from their validated JSON reports. Only the stack-specific jobs merge raw test
artifacts. `accept` requires the shared blocking checks via `after-required` and
explicitly needs `coverage-full` because it is a local extension. Visual regression
and frontend absolute budgets are advisory. After acceptance, `image` uploads the built images. The same `Release` run consumes the verified archive. Only downstream jobs
receive the additional permissions they need.

### Production release

Run `gh workflow run github-release.yml --ref main -f operation=release -f bump=patch`.
Leave `main_sha` empty for a deliberate manual attempt. The n8n clock still
uses the `monori-release` repository dispatch every five minutes during migration.
For cutover, pause it and drain outstanding runs before enabling the new trigger.
Do not run two schedulers.

The new Monori Release Clock sends a GitHub `workflow_dispatch` request to
`POST /repos/alchemmist/monori/actions/workflows/github-release.yml/dispatches`:

```json
{"ref":"main","inputs":{"operation":"release","bump":"patch","main_sha":"<40 lowercase hex digits>"}}
```

The run title `Release <main_sha>` records the requested SHA even if `main`
advances during dispatch. This is a precondition, not a checkout override. Admission rejects a
mismatch with `github.sha` before reserving a lease. A later fast-forward must
retain that protected ancestor. A pinned request cannot restart a failed SHA or
enter Dev-only or maintenance mode. `expected_sha` is the separate GitOps
precondition for maintenance. Automated releases retain rolling compose tags;
manual requests publish immutable tags only.

Issue #853 is a
receipt only; editing any issue cannot start Release. Run-level concurrency serializes
candidates. Admission pins the protected main SHA. Verification, publication,
Dev, browser shards, migration, Prestable, the one-hour environment timer,
production promotion and notes share a run ID. Dev and downstream are internal
workflow calls only. No manual dispatch is needed between stages. Stop the run to
veto promotion. Use the same entry point for exceptional reconcile or rollback.

`Admission: admitted` means checks can start, not that they passed. Only `qg-verified`
confirms the candidate. A non-admitted tick (`busy`, `unchanged`, `quality-failed`
or `retry-exhausted`) fails the admission report without Actions write permission.
Inspect `qg-admit` and the run summary before assuming any quality check ran.

The repository renderer runs upstream QG generation and validation in isolation, then
binds the external resolver call to `scripts/release/train.py` in the protected admission
job. Use the wrapper above, not bare `qg generate`. Admission uses a GitHub job concurrency
group and an immutable `monori-train-lease-v1` artifact from admitted runs. Do not delete
active train runs or artifacts. This assumes GitHub artifact visibility and retention;
it is not a permanent external lock. Until enrollment the base is the common GitOps image SHA.
After enrollment the base requires a successful `production` deployment with matching
GitOps SHA and all three image digests. Missing statuses, drift and failed rollouts block
admission. The Argo CD observer verifies convergence at promotion time, not continuously.

Busy or unchanged ticks skip verification. A failed SHA waits for a new commit or fresh
manual dispatch; only the legacy clock retries explicit infrastructure conclusions (`timed_out`, `startup_failure`, `stale`)
at most twice. Unknown failures are treated as quality failures.
Only attempt one can verify and claim a candidate. The new clock can retry
`publish` by job ID at most twice (attempts 2 and 3) before Dev. It requires a
failed `Transient registry failure` step on a pinned dispatch. The marker is
limited to exhausted registry transfers with an unambiguous 502/503/504,
connection reset, I/O or TLS handshake timeout. Authentication, digest,
verification, mixed and unknown errors do not qualify. Each pinned retry checks
all previous markers and that protected main has not moved. The publisher
revalidates the original successful graph, unexpired archive digest, current lease and
production base. Dev and promotion use the new publication attempt, not an earlier
manifest. Cancellation, migration, soak and promotion failures are never retried by
the clock. If only notes fail, rerun the failed notes job. For expired artifacts or unexpected GitOps drift,
stop scheduling and reconcile before recovering the lane. Do not move the base to the
latest tag or bypass a failed verification.

The serialized publisher checks the latest lease, run, graph, base, candidate receipt and
archive digest before registry login. It uses the pinned Socrat image updater, not its
moving-branch guard: the GitOps commit is made only over the admitted baseline and pushed
without force. A newer `main` tip never replaces the candidate SHA.

The PR builds WebAssembly once for web consumers. The bundle check downloads
`web-dist` and only rebuilds the base revision. Browser performance still
builds both production stacks on one runner to avoid cross-host timing bias.
Tests upload coverage data as part of the same job. Python and web coverage
merge their own two shards, enforce the thresholds and compare against the
base SHA cache when available. Run `make coverage-diff` locally for both.

## Historical parity map (issue 424)

| Previous check | Quality Graph node | Implementation |
| --- | --- | --- |
| workflow graph freshness | `workflow-graph` | `scripts/release/render.py` |
| formatting | `fmt-check` | existing `make fmt-check` |
| triple quotes | `triple-quotes` | `quality-graph-python` |
| lint suppressions | `suppressions` | `quality-graph-python` |
| rounded left accents | `rounded-left-accent` | PR diff only: reject left borders and sharp inset stripes ≥2px on rounded elements in `web/src` |
| hardcoded web colors | `hardcoded-colors` | Monori-specific checker |
| documentation links | `docs-links` | existing `make docs-links` |
| lint and generated files | `lint` | existing `make lint` |
| object annotations | `object-annotations` | `quality-graph-python` |
| unsafe type casts | `type-casts` | Monori-specific checker |
| strict typing | `type` | existing `make type` |
| static analysis | `analyze` | existing `make analyze` |
| time bombs | `time-bombs` | `quality-graph-python` |
| fast, medium, and slow tests | `test-*` | existing Make targets |
| flaky tests | `flaky-tests` | Monori discovery and repetition commands |
| frontend build | `build` | existing `make build` |
| total and changed-line coverage | `coverage` | existing `make coverage-diff` |
| local changed-line mutation testing | `mutation` | existing `make mutation-diff` |
| bundle regression | `bundle-size` | Monori measurement producer |
| browser performance | `frontend-performance` | existing performance producer |
| dependency and secret audits | `audit` | existing `make audit` |

The scheduled backend, browser, and full-mutation runs remain in their existing
workflows during bootstrap. They are default-branch health and performance jobs,
not pull-request graph nodes.

## Rollout

1. Open the bootstrap pull request with both the legacy and generated workflows enabled.
2. Compare every mapped node on that pull request. Record any intentional difference.
3. Merge the bootstrap without changing branch protection.
4. Open a probe pull request from the updated default branch. This is required because
   trusted publication reads topology from the base branch.
5. Confirm the complete dashboard, commands, approvals, labels, reruns, and fork-safe run.
6. Change branch protection to require only the aggregate `Quality Graph` check.
7. Remove the superseded PR orchestration and its tests. Retain the Make targets and
   Monori-specific producers referenced by `qg.yaml`. Completed after the probe
   pull request confirmed the generated graph and publisher lifecycle.

## Rollback

Before branch protection changes, disable or remove the two generated workflows;
the legacy workflow remains authoritative. After branch protection changes, restore
the legacy required checks first, then disable the generated publisher and runner.
Never remove both required-check paths in the same branch-protection operation.

### Production deployments and rollback

Technical jobs use `environment.deployment: false` to retain environment protection
without creating deployment records. The production record is created explicitly for
the candidate SHA, not the current default branch tip of `workflow_run`. Beta remains
independent. Promotion and maintenance share the serialized `monori-release` lane.

1. Configure an Argo CD token with **only** `applications, get, default/monori` as the
   environment secret `ARGOCD_MONORI_TOKEN` in **both** `production-auto` and `production`.
   Do not grant sync, Kubernetes credentials, or access to other applications.
2. In Actions → Release → Run workflow on `main`, choose `reconcile`, set `expected_sha`
   to the full current GitOps SHA and approve the `production` environment. This checks
   the live app and records the existing revision without modifying GitOps. Wait for a
   quiet release lane before enrollment. This is also the recovery procedure after
   investigating an interrupted rollout. It explicitly acknowledges any previous
   completed verified candidate, so do not reconcile while a publication is pending.
3. Once enrolled, the publisher records `in_progress`, updates GitOps and waits up to
   15 minutes for `Synced`, `Healthy`, the three expected component deployments, exact
   digest set, the public Monori page and a final GitOps readback. Only then does it
   record `success` and continue to GitHub Release. A failed or interrupted deployment
   blocks the next train. Restore observer access rather than bypassing the gate.
4. For rollback, verify schema and sync-data compatibility, backup availability and that
   Harbor retains the three target digests. Choose `rollback`, enter the **current**
   full GitOps SHA and the **previous successful** Monori deployment ID, acknowledge
   the migration review, and approve production. No database restore, migration reversal,
   rebuild or new release tag is performed. The train remains on hold after rollback.
   Review the fix on main before using `reconcile` on the restored SHA to resume.

## Blocking maintainability checks

Both compare the PR head with its merge base in `server/app`, `web/src` and
`kernel/src`. Run `python3 scripts/maintainability.py TOOL origin/main HEAD`.
For exact reproduction substitute the PR base SHA for `origin/main` and the
PR head SHA for `HEAD`. Both commands resolve the merge base internally.
Tooling changes also trigger both jobs to exercise the integration.
Both commands exit nonzero on findings. Existing debt may stay flat or fall;
improvements elsewhere cannot offset a regression in another function.

- `jscpd` (via npm) reports new clone fingerprints at 70 tokens and 10 lines.
- `rust-code-analysis` (install `rust-code-analysis-cli` 0.0.25) blocks new
  functions above 10 and increases that end above 10. Debt sums excess points per function, excluding
  nested scores. Matching uses renamed paths, scopes, names and occurrence;
  renamed functions and reordered anonymous callbacks can appear new.

### Integrity gates

Six independent blocking operations run on matching PR paths and on the release train.
Run `node ci/quality_graph/checks/<operation>.mjs origin/main` on committed changes.

- `test-count` and `assertion-count` reject a net loss of recognized test declarations
  or assertion statements across changed Python, JavaScript, TypeScript and Rust files.
  A move is allowed. A sample location is not necessarily the removed statement.
- `test-disabled` rejects new skip, focus and expected-failure markers.
- `assertion-stubs` rejects common literal-true assertions.
- `lint-disabled` rejects new explicit off entries in web lint configuration.
- `quality-floors` protects numeric mutation and coverage floors in the Makefile,
  graph commands and Vitest configuration.

These checks compare line patterns, not program semantics. Parameterized cases count
as one declaration. Reformatting or consolidating tests can affect counts, and new
assertions can offset deleted ones. Inspect the base and head when a check fails.
Run `node --test ci/tests/integrity.test.mjs` for regression fixtures.

### Stop on first failure

GitHub Actions gates each dependent job on successful prerequisites. Any
mandatory check failure blocks Release Accept, Release Build, `qg-verified`,
publication and deployment. Independent jobs may finish; inspect the first
failed job rather than assuming every skipped job failed. Visual regression
and absolute frontend budgets are advisory even at the handoff. The frontend
performance comparison is mandatory. CodeQL and Dev Chromium use native matrix
fail-fast. Advisory PR preview shards retain both sets of evidence.

Until cutover only, the legacy `monori-release-control` handler can also
cancel a failed verification. Never cancel a migration or production rollout
in response to an unrelated CI failure. A new push does not preempt a release.
