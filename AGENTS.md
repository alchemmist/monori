# Monori agent instructions

Start at [docs/README.md](docs/README.md). Choose the narrowest relevant route;
nothing is required reading in sequence. Check constraints and decisions, then
verify important behavior against implementation and tests.

Maintain the wiki as part of implementation, without a separate request.
Correct errors you find, capture durable constraints, preserve useful history
and update canonical pages and links before adding pages.

Before committing or finishing, review the complete change against the
[maintenance checklist](docs/wiki/maintenance.md): architecture, contracts,
domain behavior, storage, dependencies, configuration, operations, development,
tests, limitations, troubleshooting and decisions. Update affected knowledge
in the same logical change, including entity and symptom routes for renamed,
added or removed concepts. Run `make wiki-check` for wiki edits. A task leaving
relevant knowledge inaccurate or materially incomplete is unfinished. Skip
artificial edits when nothing durable changed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## Language

Use English for committed project content and GitHub communication, regardless
of the language of the request. This includes commit messages, branch and tag
names, documentation, issue and PR titles and descriptions, comments, reviews,
review replies, status updates, labels and release notes.

## Issues

Apply the relevant repository labels to every GitHub issue when you create it.

## Pull requests

Create every PR as a draft. Keep it in draft until it passes the `ready-to-merge`
pre-review checks, then mark it ready for review (open, non-draft).
**Never convert an open, non-draft PR back to draft.** Keep it open while
fixing CI failures, resolving conflicts or addressing review feedback.

A successful admission job is not evidence that the Quality Graph ran.
Verify the required checks for the exact PR head before merging.

Use the [ready-to-merge skill](.agents/skills/ready-to-merge/SKILL.md) when opening
a PR, preparing it for review or addressing review feedback. Follow its draft,
CI and review-thread gates before marking ready or requesting reviewers.
Same-repo previews start **after** ready. Check the current head's
`Preview E2E (advisory)` status separately. Never use a preview link, stale
head or advisory run instead of Quality Graph. Follow the [preview and
release handoff](docs/development.md#preview-and-release-handoff), including
fixture obligations, fork restrictions and production escalation.

**Every PR must target `main`.** Do not stack PRs against feature branches,
even temporarily or to stay under the size limit. If a change depends on an
unmerged PR, wait for it to land, then rebase onto updated `main` before
opening the dependent PR.

Plan the rollout before splitting a feature. Choose atomic changes that are
safe to deploy independently, even if the next PR never ships. Preserve existing
contracts while consumers migrate. If compatibility code is temporary, open a
cleanup PR against `main` as soon as the last consumer migrates. If a feature
requires several pieces to work, keep it behind a default-off feature flag
until all required pieces are deployed.

**Keep every PR under 1,000 changed lines.** Count additions plus deletions
against `main`, including tests, docs and generated files.
Check `git diff --shortstat origin/main...HEAD` before opening a PR and before each
push. At 1,000 lines or more, split the work into smaller, independently
reviewable changes. Keep each change safe to merge with its tests and docs.
Quality Graph blocks PRs above 1,500 changed lines. This safety margin does
not raise the 1,000-line planning limit.

**Keep production source files below 500 physical lines.** Tests, documentation
and design prototypes are outside this check. Blank lines and comments count.
Split by responsibility, not by arbitrary line ranges. After committing, run
`node ci/quality_graph/checks/file-size.mjs` to check the entire committed tree.

For multi-PR features, we recommend posting an implementation plan as a comment
on the tracking issue before coding. List the PRs in order, what each delivers
and any dependencies. Update the comment with PR links as you go. In each PR
description, link to the plan if available, identify the step (e.g. 2 of 5)
and explain what this PR covers and what remains for later PRs.

## Release automation

Edit the graph and `scripts/release` templates, not generated workflows. Follow
[delivery checks](docs/wiki/changes.md#delivery-and-quality) and validate offline;
do not dispatch, retry, cancel or approve a release to test a change. Preserve
protected-main admission, mandatory gates and the separation between release
scheduling and deployment. Independent jobs can finish after a failure.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:

- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:

- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:

- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:

- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:

```text
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
