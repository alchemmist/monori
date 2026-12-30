# Maintaining the repository wiki

[Agent policy](../../AGENTS.md) applies even without a separate documentation request. Start at the [router](../README.md); follow one task, entity or symptom to its evidence. Check named symbols and tests on the target branch. A historical handoff, comment or open PR is not current behavior.

## Review the whole change

```sh
git status --short
git diff --stat origin/main...HEAD
git diff --cached --stat
git diff --stat
```

Read the relevant hunks too, including new files. Search old and new names in code, tests, configuration and prose. For an unexplained constraint use `git log --follow -- path`, `git log -S 'symbol' -- path` and `git show HASH -- path`. Verify both sides of any claimed transition; don't infer intent from a revert.

| If the change affects | Update or verify |
| --- | --- |
| Architecture, dependencies, caching, internal protocols | [Runtime](runtime.md), [change recipes](changes.md), binding contracts and invalidation tests |
| Domain behavior, API or storage | User guide and example, [API](../api.md), schema and upgrade paths; regenerate the diagram, never hand-edit the marked block |
| Flags, operations, failures, recovery or known limits | Config defaults, relevant runbook, [symptoms](symptoms.md) with a distinguishing first check |
| Setup, tests, generated files or delivery | [Development](../development.md), validation commands, graph routing and release gates |
| Important name, decision or investigation | [Entities](entities.md), inbound links, [decisions](decisions.md) with evidence and supersession; link records as historical |

Edit the canonical page first. Add a page only for a distinct lookup need; give it an inbound route and source or test links. Link each direct `docs/wiki/*.md` child from the router with a relative inline link (`wiki/name.md`); put deeper topic pages behind a linked index. Keep existing paths and heading anchors when possible. Keep proposals separate and identify unresolved questions. Record observed and inferred failure modes separately. Do not copy secrets, customer data or historical author details into examples.

## Repository versus browser

[Vite content](../../web/src/content.ts) eagerly imports `docs/*.md` in the docs module. Only `NAV` entries have browser slugs. Keep repository-only guides under `docs/wiki/`; do not assume that omission from navigation makes anything private. In browser articles use sibling links to registered slugs. [MarkdownPage](../../web/src/components/MarkdownPage.tsx) rewrites relative paths as `/docs` routes, not repository paths. For repository-only references in a published article use a full HTTPS URL or a plain code path. Test changes with `cd web && npx vitest run src/content.test.ts` after [setup](../development.md#finance-kernel-toolchain).

## Verification

Stage new Markdown files explicitly so Git-based checks see them. From the root:

- `make wiki-check` runs navigation tests and offline [Lychee](../../.lychee.toml) checks of tracked Markdown paths and fragments. Requires Python 3 and installed Lychee (use `make tools` for local setup). No network or credentials needed for the check.
- `make lint-md` checks Markdown style after web dependency installation. `make lint-docs` compares the generated SQLite diagram. `make docs-links` also checks external URLs and is the existing [Quality Graph](../../qg.yaml) entry.
- Exercise the changed route from [AGENTS.md](../../AGENTS.md) and follow a real example to source and tests. Check any command's prerequisites and effects before running it. Distinguish tests run from suggested diagnostic steps. Link checks do not prove browser routing, semantic accuracy or deployed state.

The Python mutation check runs [wiki navigation tests](../../ci/tests/test_wiki.py)
before evaluating mutants. A `FileNotFoundError` for `mutants/AGENTS.md` or
`mutants/docs/README.md` means the sandbox lacks test inputs. Check both copy
steps: [the launcher](../../scripts/mutmut.sh) stages `AGENTS.md`, the router
and `docs/wiki` in a temporary workspace. The `also_copy` list in
[pyproject.toml](../../pyproject.toml) copies `AGENTS.md` and that workspace's
`docs` directory into `mutants/`, not the full checkout's documentation.

For periodic audits, compare recent changes by subsystem with these routes. Sample one read, one write, one failure and one upgrade. Remove obsolete instructions, preserve useful historical evidence, and avoid cosmetic churn.
