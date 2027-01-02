# Production hotfix

Use `hotfix.yml` to deploy a reviewed source revision or [manual rollback](#manual-rollback)
to restore a previously verified image set. Both require `production` approval.
Neither is a mode of the regular [Release workflow](quality-graph-migration.md#production-release).

## Fast deploy: any branch, tag or commit

Open [Production hotfix](https://github.com/alchemmist/monori/actions/workflows/hotfix.yml)
→ **Run workflow**. Leave **Use workflow from** at `main` (trusted deployment
code). In **Version to deploy** enter the application version, default `main`.
No other input is required for a fresh build.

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
  The revision must support this three-image contract. Hotfix runs skip the unit
  and container smoke suites, Dev and Prestable. Production rollout checks remain.
- To reuse an already published set, enter the same SHA and original successful
  publisher's run ID in `existing`. Verify the production baseline, available
  artifacts and digests before approval. Leave blank for a fresh build.
- Check the current GitOps pins against Argo and the public endpoint. A previous
  failure status alone does not identify the live images. If production changes
  while you review the fix, stop and review the new diff before approving.

## Recovery

The production probe returns as soon as the exact images, Argo health, public
endpoint and GitOps agree. It allows 36 minutes for a cold rollout (including
up to 30 minutes for image warming and four for schema checks), then probes
once more before declaring failure. The regular release also checks the public
revision. The hotfix job reserves time for a separate rollback probe.

A failed hotfix rollout attempts a rollback only if GitOps and the latest
deployment still identify this fix and both immutable source revisions
declare the same four-digit PostgreSQL revision. Missing or different markers stop automatic rollback. Check the
live `alembic_version` read-only, all serving image IDs, the public revision
and the active Argo operation before recovery. A failed rollout may already
have migrated the database. Never lower the marker or re-pin an older schema
hook. Cancellation, API failures or a runner loss may require manual recovery.
Never assume a failed run recovered.

## Manual rollback

1. Identify the **current** full application SHA pinned in Homelab for `front`,
   `back` and `sync` (`expected_sha`). This is not the Homelab commit or the
   rollback target. Select a **previous successful** `monori-rollout` deployment
   on `production` (`deployment_id`), not an Actions run or release tag. Verify
   that Harbor still has all three target digests.
2. Check backup availability and verify the target images can use the current
   database schema and sync data. If uncertain, stop and prepare a forward fix.
3. Dispatch `rollback.yml` (`workflow_dispatch`) from protected `main` and
   approve the `production` environment only after checking both revisions.

   ```sh
   gh workflow run rollback.yml --ref main \
     -f expected_sha="$CURRENT_SHA" -f deployment_id="$TARGET_DEPLOYMENT_ID" \
     -F migration_reviewed=true
   ```

4. Stop if the current pins changed. Verify GitOps readback, Argo health,
   serving digests and the public endpoint. Rollback restores pinned images
   only. It does not rebuild, create a release tag, reverse a migration or
   restore user data.

## Regular releases after a repair

A hotfix or rollback does **not** pause regular releases. Check outstanding
candidates immediately. Coordinate scheduling with the operator if a release
could overwrite the repair. Merge all intended fixes into `main` through normal
review and Quality Graph, including any stacked fixes. The next release checks
the current GitOps baseline and live health and repeats the full pipeline.

## Verify hotfix images without deploying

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
