---
name: ready-to-merge
description: Use when opening a Monori pull request, preparing it for review, or addressing review feedback until it is ready to merge. Stop before merging.
---

# Ready to merge

Adapted from [Homelab's ready-to-merge skill](https://github.com/alchemmist/homelab/blob/1f162063ba8f631fa0f6ae3afcb419d3430334f4/.agents/skills/ready-to-merge/SKILL.md).
Follow the [contribution conventions](/docs/development.md#conventions)
and the language rules in [AGENTS.md](/AGENTS.md).

1. **Resolve merge conflicts first.** Before opening a draft or starting any
   review or CI round, fetch `origin/main` and run
   `git merge-tree --write-tree HEAD origin/main` on the PR branch.
   Exit 0 means clean, 1 means conflicts;
   investigate any other error before proceeding. If conflicts exist, merge
   `origin/main` into the PR branch, reconcile both sides' intended behavior,
   run focused checks, commit and push the resolution to the PR branch. Recheck
   against the latest `origin/main` before continuing. If the intended behavior
   is unclear, stop and request clarification rather than guessing.
2. **Create new PRs as drafts.** Use the available GitHub integration (MCP, API or CLI) to
   create the PR in draft state. GitHub MCP and the REST API support `draft: true`.
   Verify that the created PR is a draft before continuing.
   GitHub automatically requests code-owner review for non-draft PRs, so requesting
   a reviewer or marking a PR ready is the final handoff, after steps 3–5 pass.
   Keep drafts in draft until step 6. **Never convert an open, non-draft PR
   back to draft.** For an existing non-draft PR, skip creation and keep it open
   through all subsequent CI failures, conflicts, feedback and blockers.
3. **Process one review round.** Fetch all review threads, review submissions and
   PR discussion comments, including bot feedback and outdated unresolved threads.
   Paginate until every item has been inspected. Process unresolved feedback one
   item at a time and keep a local mapping from each actionable thread to its fix
   commit.
    - **Fully or partly actionable:** implement the applicable change, verify it
      and commit the change locally. Threads requesting the same correction may
      share one fix commit; map each thread to it without creating duplicate or
      empty commits. Do not push, claim it is fixed or resolve it yet.
    - **Not applicable:** reply where the feedback was posted with a concrete
      reason supported by the code, contract or test. Resolve it only if it has a
      resolvable review thread; a PR discussion comment needs only the reasoned
      reply. If applicability is unclear, ask for clarification there and keep
      the item outstanding.
    - For actionable discussion comments without a resolvable thread, apply the
      same fix-and-reply process and track any outstanding work explicitly.
4. **Publish the batch.** After processing the round, push the accumulated commits
   together. Verify the commits are on the remote PR branch. Then reply in each
   fixed thread with a clickable commit link and explain what changed. For a
   partial fix, explain which part was not adopted and why. Resolve a thread only
   after replying and only when no requested work or clarification remains.
5. **Verify the current head.** Read the remote PR head SHA and check the full
   required CI, including the `Quality Graph` aggregate described in the
   [CI documentation](/docs/quality-graph-migration.md). Local tests or
   individual successful jobs do not replace the aggregate. Pending, missing,
   skipped, cancelled or failed required checks do not prove success. Inspect
   failures, fix them within the task's scope, push and repeat on the new head.
   While checks are running, continue monitoring; do not hand off as ready.
   Fetch feedback again after CI finishes and repeat steps 3–5 for new findings.
6. **Hand off for review.** Immediately before marking ready or requesting review,
   repeat the conflict check in step 1. If a fix was needed, repeat steps 3–5.
   Recheck that the head SHA is unchanged, required CI succeeded for that SHA,
   and every existing review item is addressed with no unresolved threads.
   Only then mark a draft ready for review (open, non-draft).
   Code-owner review is requested automatically;
   avoid duplicate requests. A new push invalidates the previous readiness check.
7. **Inspect the ready preview.** Follow the [preview and release handoff](/docs/development.md#preview-and-release-handoff).
   This happens after ready, not in draft. Compare the current head with the
   sticky preview comment and `Preview E2E (advisory)` commit status. Inspect
   both shards and their evidence. Investigate actual defects and report
   missing coverage separately from required checks. Forks cannot use this
   privileged deployment path. Never repopulate reviewer data or operate a
   production gate to fix a PR. On push repeat steps 1–7 for the new head.
8. **Repeat and stop before merge.** Address subsequent feedback through the same
   cycle. Report **ready to merge** only when the latest head merges cleanly
   into `main` and passes required CI,
   review rounds are complete, no threads remain unresolved, and required
   approvals and branch protections are satisfied. If only human approval is
   pending, report **ready for review**, not ready to merge. If progress needs
   external access, a maintainer decision or clarification, preserve the current PR state
   and report the concrete blocker and evidence. Never merge the PR, enable auto-merge
   or bypass protections as part of this skill.
