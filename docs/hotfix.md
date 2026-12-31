# Production hotfix

## Fast deploy: any branch, tag or commit

Open [Production hotfix](https://github.com/alchemmist/monori/actions/workflows/hotfix.yml)
→ **Run workflow**. Leave **Use workflow from** at `main` (trusted deployment
code). In **Version to deploy** enter the application version, default `main`.
No other input, local checkout, worktree or Harbor login is required.

```sh
gh workflow run hotfix.yml --ref main -f source=main
```

Replace `main` after `source=` with a branch, a tag or a SHA. Use `refs/heads/name`
or `refs/tags/name` for collisions. Short SHAs must be unique (7+ hex digits).
The check summary pins the resolved commit. Moving the branch after resolution
does not change what you approve. A rebuild of the live revision is allowed.

- This deploys the **entire selected tree**, including merges and migrations.
  Review the diff, the source's trustworthiness and database compatibility in both
  directions before approving **production**. Do not approve irreversible writes.
- GitHub builds the selected revision's front, back and sync Dockerfiles in
  parallel, publishes unique Harbor tags and verifies the revision labels.
  The revision must support this three-image contract. Manual runs skip the unit
  and container smoke suites, Dev and Prestable. Production rollout checks remain.
- To reuse an already published set, enter the same SHA and original successful
  publisher's run ID in `existing`. This requires the same confirmed production
  deployment and available artifacts and digests. Leave blank for a fresh build.
- A confirmed rollback or an unhealthy current application does not prevent
  a manual repair. A changed deployment invalidates approval; restart the run.
  Resolve unconfirmed deployments or GitOps drift before proceeding.

## Recovery

The production probe returns as soon as the exact images, Argo health, public
endpoint and GitOps agree. It allows 36 minutes for a cold rollout (including
up to 30 minutes for image warming and four for schema checks), then probes
once more before declaring failure. The regular release also checks the public
revision. The hotfix job reserves time for a separate rollback probe.

Check Argo health and the public endpoint. A failed rollout attempts a
rollback only if GitOps and the latest deployment still identify this fix
and both immutable source revisions declare the same four-digit PostgreSQL
revision. Missing or different markers stop automatic rollback. Check the
live `alembic_version` read-only, all serving image IDs, the public revision
and the active Argo operation before recovery. A failed rollout may already
have migrated the database. Never lower the marker or re-pin an older schema
hook; restore compatible pins and verify convergence before reconciliation.
Cancellation, API failures or a runner loss may require manual recovery:
use [Release](https://github.com/alchemmist/monori/actions/workflows/github-release.yml)
→ `rollback`, current full GitOps SHA, previous successful deployment ID,
and the compatibility confirmation. Never assume a failed run recovered.

## Resume regular releases

Regular promotion is held after a hotfix or rollback. If needed, open a PR into `main`
from the fix branch (or cherry-pick the application changes if the branch
has diverged). Include every still-live stacked fix. Wait for Quality Graph
and merge. GitHub disallows automatic PR creation by `GITHUB_TOKEN` here.
Only after checking that main preserves the live fixes and outstanding release
candidates are safe, use **Release → reconcile** with the current live SHA.
Reconcile is an operator acknowledgment, not proof of patch equivalence.

## Retry a failed upload

Use **Re-run failed jobs** within three days. Archives are scoped to this run,
component and resolved SHA, not the attempt number. The publisher checks the
complete set, publishes the three images concurrently, sends large layers in 4 MiB chunks and verifies each remote
manifest and source label. A retry skips matching published manifests. After
archive expiry, rebuild with a fresh dispatch using the original full SHA.
Runs created before this change retain the old workflow and need a new dispatch.

For a registry-only check, select `publish_only` and leave `existing` empty.
No deployment job will run. To deploy those verified images, start another
run with the same full SHA and the successful run ID in `existing` while the
production baseline is unchanged. Backend builds can read the existing cache. Frontend builds overlap npm
installation with WASM compilation and skip remote cache restoration.

## Sync browser layers

The production sync image inherits the repository's public **browser-only**
Linux/amd64 base by digest. It contains no preview application, fixtures or
credentials. Keep `uv.lock`, `deploy/beta/Dockerfile.browsers`, the runtime
base digest and the Playwright compatibility check in `deploy/Dockerfile.sync`
in sync. Verify a replacement's source and manifest before updating the pin.
The first publish to a registry project or first pull on a node can be cold.
Subsequent builds reuse identical browser and OS blobs until that pin changes
or the cache is evicted. Older source revisions use their own Dockerfiles.
