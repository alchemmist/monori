# Production hotfix

Use this only for an urgent, reversible application change. The shared GitOps
contract requires one revision for front, back and sync. No local registry
credentials or images are needed. Start from a clean, up-to-date `main` with
`gh` authenticated and SSH push access to the repository:

```sh
make hotfix name=payment-timeout
cd ../hotfix-payment-timeout
# Edit the application and its regression test. Keep any staged request workflow.
git add -p
git commit -m 'Fix payment timeout'
git push -u origin HEAD
```

The new worktree starts at the confirmed production SHA, not `main`. For an
older release without the request workflow, the helper stages the exact
main-branch signal file; pushing it needs permission to update workflow files.
Alternatively use a plain branch from production and launch
[Production hotfix](https://github.com/alchemmist/monori/actions/workflows/hotfix.yml)
from **main** with `hotfix/name` or a reachable full SHA and an incident reason.
Do not launch a second run if the push already triggered one.

## Approval

1. Review the exact base-to-candidate comparison in the check summary. Only
   1–20 files in application/test paths are eligible. No merges, migrations,
   dependency, infrastructure or build changes. Confirm writes remain compatible
   with the old binaries. Reject obsolete attempts and incompatible changes.
2. GitHub builds three images in parallel, runs server unit tests, frontend
   unit tests and container checks, then publishes unique tags to Harbor.
   No Dev or Prestable promotion. Review the published digests before approving
   **production**. Only this approval authorizes the GitOps write.
3. For an already published set, dispatch on main with the same source SHA
   and the original **run ID** in `existing`. This reuses the manifest only
   while the exact previous production deployment is current and artifacts
   and Harbor digests remain available. Arbitrary registry tags are not inputs.
4. Check Argo health and the public endpoint. A failed rollout attempts a
   rollback only if GitOps and the latest deployment still identify this fix.
   Cancellation, API failures or a runner loss may require manual recovery:
   use [Release](https://github.com/alchemmist/monori/actions/workflows/github-release.yml)
   → `rollback`, current full GitOps SHA, previous successful deployment ID,
   and the compatibility confirmation. Never assume a failed run recovered.

## Resume regular releases

Regular promotion is held after a hotfix or rollback. Open a PR into `main`
from the fix branch (or cherry-pick the application changes if the branch
has diverged). Include every still-live stacked fix. Wait for Quality Graph
and merge. GitHub disallows automatic PR creation by `GITHUB_TOKEN` here.
Only after checking that main preserves the live fixes and outstanding release
candidates are safe, use **Release → reconcile** with the current live SHA.
Reconcile is an operator acknowledgment, not proof of patch equivalence.
