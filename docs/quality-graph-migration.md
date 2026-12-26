# Quality Graph migration

Issue 424 migrates CI orchestration to `qg.yaml`. The generated
workflows and `.quality-graph/manifest.json` are committed build artifacts and
must not be edited by hand.

## Selective checks (issue 745)

Read the graph from left to right. This sketch groups related tools and omits
secondary dependencies. The executable graph is in `qg.yaml`.

```mermaid
flowchart LR
    root[Validate graph] --> fmt{Formatting?} --> pretty[Prettier]
    pretty --> docs{Docs?} --> md[Markdownlint] --> links[Links]
    pretty --> infra{CI / infra?} --> config[YAML and shell checks]
    root --> src{Source?} --> policy[Suppressions]
    policy --> py{Python?} --> ruff[Ruff] --> static[Bandit / Vulture]
    static --> unit[pytest unit] & integration[pytest integration]
    unit & integration --> pc[Python coverage] --> pm[Python mutation]
    policy --> rust{Rust?} --> rustfmt[Rustfmt] --> clippy[Clippy] --> cargo[Cargo tests] --> parity[Parity]
    pretty --> web{Web code?} --> policy
    pretty --> css{Stylesheets?} --> styles[Stylelint]
    styles --> design[Colors and accents]
    policy & web --> lint[ESLint / Oxlint] --> knip[Knip]
    lint --> styles
    css & web --> wasm[WASM]
    wasm & lint --> types[TypeScript]
    styles & wasm & knip & types --> vu[Vitest unit] & vc[Vitest components]
    web & vu & vc --> wc[Web coverage] --> wm[Web mutation]
    unit & integration & vu & vc --> browser{Browser inputs?}
    browser -->|yes| slow[Playwright] --> perf[Performance]
    slow --> delivery{Web build?} --> build[Build] --> bundle[Bundle size]
    slow --> tests{Test files?} --> flaky[Flaky tests]
    browser -->|no| delivery & tests
```

CSS under `web/src/` has its own path through Stylelint and design checks.
Both Vitest suites read stylesheet files directly (`theme.test.ts`,
`YearGrid.layout.test.ts`, `truncation.test.tsx`). They rejoin the code path
using `join: active` and still require the WASM artifact on either route.
Playwright, performance, the build and bundle checks remain downstream.
The coverage and mutation gates target TypeScript, not CSS. A mixed diff
activates each relevant branch; there is no global CSS-only early exit.
A new file type under `web/src/` must be classified in `web-code-changed`
or `stylesheet-changed` before workflow validation can pass. Each npm audit
tracks its own dependency inputs, plus shared configuration. Main still runs
all checks.

`workflow-graph` is the only entry. Decisions sit at the stage that needs
them. When the browser decision is false, its bypass still reaches the build
and flaky-test decisions. When true, those decisions wait for Playwright.
For example, a backend test alone can reach flaky discovery without a browser
run. A failed Playwright run cannot take the bypass.

Quality Graph 0.2.20 routes the pull request through Git pathspec conditions. A check with multiple alternative triggers uses `join: active`.
Artifact consumers require every producer to succeed. A change to `Makefile`,
`qg.yaml`, shared CI scripts or the workspace Python configuration selects the
full graph. A README change does not compile Rust. Top-level Markdown files
under `docs/` do affect the frontend: Vite embeds them via `web/src/content.ts`.
The workflow validation job rejects tracked files without any matching route.

The `browser-changed` decision covers production and browser harness inputs.
Backend unit tests and unrelated JSON changes do not start Playwright or the
performance comparison. Rust changes still trigger both. `test-files-changed`
selects flaky discovery for pytest, Vitest and Playwright test paths. Shared CI
changes still select all checks. Routing tests use Git pathspecs in a temporary
repository and include mixed changes.

Regenerate from the repository root:

```sh
uv lock
uv run --locked --group quality-graph qg generate
uv run --locked --group quality-graph qg validate
python3 scripts/check_quality_paths.py
```

The `main-checks` DAG runs every review operation on main without PR routing.
Keep its artifact dependencies aligned with the review nodes. `coverage-full`
combines the four test artifacts before saving the baseline. Acceptance waits
for all required checks, then `image` uploads the built images. The separate
`github-release.yml` workflow publishes and promotes only after a successful
main push. Both Quality Graph workflows remain read-only.

The PR builds WebAssembly once for web consumers. The bundle check downloads
`web-dist` and only rebuilds the base revision. Browser performance still
builds both production stacks on one runner to avoid cross-host timing bias.
Tests upload coverage data as part of the same job. Python and web coverage
merge their own two shards, enforce the thresholds and compare against the
base SHA cache when available. Run `make coverage-diff` locally for both.

## Historical parity map (issue 424)

| Previous check | Quality Graph node | Implementation |
| --- | --- | --- |
| workflow graph freshness | `workflow-graph` | `qg validate` |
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
| changed-line mutation testing | `mutation` | existing `make mutation-diff` |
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
