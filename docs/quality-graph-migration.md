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
Run both full suites locally with `make mutation`.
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

The PR builds WebAssembly once for web consumers. The bundle check downloads
`web-dist` and only rebuilds the base revision. Browser performance still
builds both production stacks on one runner to avoid cross-host timing bias.
Tests upload coverage data as part of the same job. Python and web coverage
merge their own two shards, enforce the thresholds and compare against the
base SHA cache when available. Run `make coverage-diff` locally for both.

### Production release

The scheduler decides **when** to request a release. `github-release.yml` has
one path: verify protected `main`, publish the verified images, deploy to Dev,
run mandatory browser E2E, then run the [staged promotion](release-environments.md#staged-promotion-runbook)
through production verification and publication. Dev and downstream are internal
workflow calls, not standalone dispatches. A manual release runs the same gates:

```sh
gh workflow run github-release.yml --ref main -f bump=patch
```

The only dispatch inputs are `bump` (`patch`, `minor` or `major`) and the
optional `main_sha`. Leave `main_sha` empty for a manual release.
The scheduler sends a pinned `workflow_dispatch` to
`POST /repos/alchemmist/monori/actions/workflows/github-release.yml/dispatches`:

```json
{"ref":"main","inputs":{"bump":"patch","main_sha":"<40 lowercase hex digits>"}}
```

When supplied, `main_sha` must match `github.sha`. It is a precondition,
not a checkout override.
A later fast-forward must retain that protected ancestor. A newer `main` tip
never replaces the candidate. Automated releases update rolling Compose tags;
manual requests publish immutable tags only.

Use the renderer above, not bare `qg generate`. It binds protected admission to
`scripts/release/train.py`. The `front`, `back` and `sync` pins in Homelab's
`deploy/monori/values.yaml` must identify one application SHA and three immutable
digests. That SHA supplies the Quality Graph diff base and the predecessor for
write checks, not the latest release tag or a previous workflow result. Admission
does not scan past runs or require a successful prior deployment. A failed
record alone neither blocks a new candidate nor proves what is serving.

`Admission: admitted` means checks can start, not that they passed. Inspect
`qg-admit` and `commissioning` if verification never starts. Only `qg-verified`
confirms the graph. The publisher checks the current run, original candidate
receipt, graph digest, GitOps base and unexpired archive digest before registry
login. Dev and downstream must use the manifest from that publication attempt.

#### Failure handling

The scheduler does not retry failed releases or cancel CI on a new push.
Investigate the first failed gate and submit a reviewed fix. Do not rerun
checks, deployment, soak or notes, or resume a candidate in another run.

The only exception is a confirmed **transient registry failure before Dev**.
The scheduler can retry the failed `publish` job by ID at most twice (attempts 2
and 3) on a pinned dispatch. Verification and candidate creation must have
succeeded, and publication must be the only blocking failure. Every failed
attempt must show a failed `Transient registry failure` step. This marker covers
exhausted transfers with an unambiguous 502/503/504, connection reset, I/O or
TLS handshake timeout. Authentication, digest, mixed and unknown failures do
not qualify. The publisher checks that protected `main` has not moved and
repeats the receipt, archive and GitOps checks. Never retry after deployment starts.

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

For production images, use [manual rollback](hotfix.md#manual-rollback). The
following applies only to the Quality Graph migration.

Before branch protection changes, disable or remove the two generated workflows;
the legacy workflow remains authoritative. After branch protection changes, restore
the legacy required checks first, then disable the generated publisher and runner.
Never remove both required-check paths in the same branch-protection operation.

## Production deployments and rollback

Technical jobs use `environment.deployment: false` to retain environment protection
without implicit deployment records. The production writer creates `monori-rollout`
for the candidate SHA. Promotion, [rollback](hotfix.md#manual-rollback) and
[hotfix](hotfix.md) share `monori-production-write`. Rollback is a separate
`rollback.yml` dispatch on protected `main` with `production` approval.

Configure `ARGOCD_MONORI_TOKEN` in both `production-auto` and `production` with
only `applications, get, default/monori`. Do not grant sync, Kubernetes credentials
or access to other applications. Before promotion, verify the current Prestable
slot and generation, the healthy production predecessor and the prepared image
pins. Stop on drift or a superseded deployment. Push without force. Require GitOps
readback, Argo `Synced` and `Healthy`, all three expected image digests and the
public [production route checks](release-environments.md#production-route-and-endpoint-verification)
before reporting success and creating the GitHub Release.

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
