# Preview and release environments

[Release](quality-graph-migration.md#production-release) always runs the full
pipeline. The scheduler decides when to dispatch it. Protected `main` checks
and image publication precede [mandatory Dev E2E](#dev-gate).
[Staged promotion](#staged-promotion-runbook) uses the same immutable images.
PR preview is advisory and cannot substitute for Dev. For emergencies, use
[hotfix](hotfix.md) or [manual rollback](hotfix.md#manual-rollback).

## Repeat the inventory

From a trusted checkout, with Bash, jq and GitHub CLI authenticated for read
access to repository rules, environments and deployments:

```sh
bash scripts/release/inventory.sh > inventory.json
jq '.main_rules, .environments[]' inventory.json
```

Keep the report local (it includes reviewer identities). Compare snapshots
before changing protections. Requests are sequential, not an atomic snapshot.
The report samples the newest deployment per environment and its newest
status, **not** the last successful release. Null means no visible record.
Creators are API actors, not proof of which workflow made the request.
Check classic branch protection separately from effective rulesets.

For context only, see the [pre-cutover inventory and proposals](https://github.com/alchemmist/monori/blob/a80d26a75c6762bf1f97998ffd7061176385a71a/docs/release-environments.md#observed-before-cutover).
They do not establish current deployment or approval policy.

## Remote E2E evidence contract

After link publication, each **Preview E2E (advisory)** shard downloads the
publisher's exact artifact by ID. It compares a fresh [Kosm observation](https://github.com/alchemmist/homelab/pull/1125)
with the public HTTPS revision and the published candidate, then rechecks the
ready PR head. Two Chromium shards run the shared behavioral suite using the public signup API, unique synthetic tenants and random passwords. The separate offline connector server remains local. `web/e2e/public-preview.spec.ts` verifies the anonymous
snapshot API returns 401 and the public dashboard and budget render in Chromium.
The browser gets no credentials or DB access. After Chromium exits the job waits
for an observation collected after completion, rejects replica or digest changes,
and checks the PR head again. Only success archives `before.json` and `after.json` in
`beta-observation-<shard>-<pr>-<sha>-<attempt>` for seven days. The job checks out the
trusted listener SHA for tooling only. It never executes the PR checkout.

The PR head receives an advisory commit status only after both shards finish. The delivery workflow fails on a failed shard, but the status is not a required merge check. A visible preview link
or a successful parent workflow does not imply that the observation passed.
On warning inspect the advisory job, check Argo health and the observer's
`workload` field, then confirm the current head before retrying. Do not reuse
an old observation for a later suite. The generated accounts live until Kosm retires the preview database. There is no cleanup by email pattern, no reviewer account reuse and no database reset. Golden dataset copies remain separate work. Browser traces stay off remotely to keep bearer tokens out of artifacts.

The shared [target check](../ci/quality_graph/checks/e2e_target.py) consumes two
independent sources. Run it from trusted code, never a PR checkout. It checks
consistency, not authenticity. Neither metadata nor the executable may come
from the browser job. Do not send DB credentials or arbitrary URLs to it.

- `candidate.json`: `target` (`pr-beta` or `dev`), positive integer `pr` for
  previews only, `revision` (full lowercase candidate commit) and `images`
  (`front`, `back`, `sync` mapped to immutable `sha256:` digests). Use the
  published Kosm digest for all three roles in the single-container preview.
  Find this file in `beta-candidate-<pr>-<sha>-<attempt>` on the trusted
  [PR beta delivery](../.github/workflows/pr-beta.yml) run for seven days.
  Select the exact publisher run and attempt, not the newest artifact by PR.
  The publisher checks the ready head before each import and after resolving
  the Harbor digest. The artifact records publication only: it can outlive a
  failed rollout or a subsequent push. Recheck the PR head at admission and
  acceptance. Never use the artifact as proof of which image is serving.
- `before.json` and `after.json`: `origin` (HTTPS origin without trailing slash),
  observed `revision` and `images` in the same format, boolean `ready`, positive
  integer `sample` increasing per observation, and `generation` (opaque string
  changing on every rollout, including replacement with the same commit).
  A trusted observer must check all serving replicas, route ownership and
  uncached public revision, and refuse mixed versions. A preview title and
  `beta-revision.txt` alone cannot establish this. Do not copy expected fields
  into observations or substitute the listener SHA for the candidate SHA.

```sh
uv run --locked --group ci python -m monori.ci.quality_graph.checks.e2e_target \
    candidate.json before.json --admit
# After all browser shards, with a new independent observation:
uv run --locked --group ci python -m monori.ci.quality_graph.checks.e2e_target \
    candidate.json before.json --accept after.json
```

Only admission emits `E2E_BASE_URL`. On failure stop, never default to Compose.
Keep the original candidate and first observation immutable across jobs. Require
both successful shards and acceptance. Keep provisioning isolated and restrict
network access. Local `make t-e2e` remains independent.

## Dev gate

`release-dev.yml` is called only by Release. It deploys the candidate against
an isolated database, runs both Chromium shards and verifies a fresh
observation after the suite.
Failure or missing evidence stops the release before shared writes. Dev cannot
run as a standalone release or authorize a later run.

The publisher archives `images.json` and `release.json` once per attempt.
The latter binds the source SHA, predecessor, run and archive IDs, archive
digest, publisher attempt and per-role image digests. Both Dev and the
production job fetch that artifact by numeric ID. Neither reads rolling tags.

After verifying the [Dev prerequisites](https://github.com/alchemmist/homelab/blob/main/deploy/monori/stages/README.md),
provision the main-only `dev` environment with `DEV_GITOPS_KEY` and
`DEV_ARGO_READ_TOKEN`. Restrict access to Dev. A missing stage writer must fail
before creating the stage deployment: otherwise checkout falls back to the read-only
workflow token and the cross-repository push fails with HTTP 403. The read-only
Dev acceptance checkout does not need the writer. Run `gh workflow run release-access.yml`
on main to check the Dev writer format, Argo read and browser gate through the
same reusable workflow boundary. Bind each stage secret name explicitly at both
ends of the call; never use `secrets: inherit` for these jobs. Require automatic sync on the
onboarded Dev application, reachable Argo read API including workload resources,
valid public DNS/TLS, a verified separate database, a candidate serving
`/revision.txt`, working signup, storage limits and an isolated runner path.
Never share the production sync writer's credentials or state with Dev.

`release-dev.yml` holds `monori-release-dev` from the GitOps update through collection of
`dev-verified-<run>-<attempt>`. Inspect Argo, the public revision, `imageID`
formats and shard logs on failure. The observer checks the configured Homelab source and reads the stage values
at Argo's exact `status.sync.revision` from public GitHub without forwarding
Argo credentials. The file must match the stage checkout byte for byte; unrelated
Homelab commits need not invalidate an unchanged workload. The observer logs the
GitOps SHA on stderr and checks Pod UIDs and runtime digests against all three
Deployments, including their desired, updated, ready and available counts. A
partial resource tree or a rollout in progress is not evidence of readiness.
Only the Dev test step receives the `dev-browser` environment's
`DEV_BROWSER_COOKIE`, restricted to main. It is an HTTPS-only, host-only
access gate, not application authentication. Never use global HTTP headers,
pass it to PR code or retain traces. The separate browser environment has no
Argo, GitOps, cluster or database secrets.

## Prestable SSO admission

Prestable admits exactly the same SSO users as production. There is no
additional developer, operator or GitHub role requirement. This does not open
access to every account in the identity provider. Preserve production's SSO-only
user IDs and linked subject mapping. Authentik uses per-provider issuers.
Validate the token with the dedicated Prestable issuer, audience and JWKS
before looking up the subject in the production identity namespace. Never
accept a production ID token in Prestable or create a new link there.
Use a distinct Prestable OIDC client,
secret and callback. No password fallback, new registration or email-based
linking is allowed. Compare the effective policies before enabling ingress;
if an existing user receives a different subject, stop rather than creating
a second account or weakening authentication. Do not run browser E2E on shared data.

## Staged promotion runbook

Dev is the migration test. Argo applies the candidate migrations to the isolated
Dev database before integrated E2E. Only a successful Dev and the required
mobile checks allow the shared production migration. There is no separate
PostgreSQL rehearsal, chart checksum or archive-specific manual approval.

The Dev CLI observer restarts a complete read-only sample up to twice after a connection timeout, reset or HTTP 502/503/504. No partial pod observations are reused. Authorization, certificate and identity errors fail immediately. A failed acceptance is not permission to rerun a deployment write.

The `production-soak` environment is a secret-free timer restricted to the
`main` branch, with a 60-minute wait and administrator bypass. It does not
replace `production` approval for emergency workflows. Before setting
`MONORI_STAGED=enabled` in `production-auto`, review the shared-DB sequence, account
admission, single sync owner and reachable real-data smoke route. The
`commissioning` job checks the flag and distinct candidate and production
revisions before publication. A missing prerequisite stops Release; it does
not select a shorter path. Do not change these settings during a run.

After Dev acceptance, `release-downstream.yml` acquires `monori-production-write`
through Prestable, soak, production verification and release publication. The
`migrate` job owns the shared schema. It uses `production-auto`, the existing
production GitOps writer and read-only Argo observers for production and
Prestable. It checks the current run and attempt, verified manifest, GitOps
predecessor, live production health and Prestable enrollment before writing.
A parked environment must be commissioned separately.

The job commits only `charts/monori/files/release-schema.json` to Homelab. Argo
runs `monori-schema` as a production PreSync Job with the verified candidate
backend digest; the database credential stays in Kubernetes. The job waits for
that exact commit and hook image, then verifies predecessor images and health
before Prestable can start. Promotion removes the request. A new migration will not overwrite a
pending request. It can reuse a successful Argo hook only for the same
request, production base and identical `server/postgres` tree. A mismatch
stops the release without replaying SQL. The normal PreSync revision check
does not replay applied SQL. A cancellation after Git push does
not undo a schema change. Inspect Argo, the request and actual database revision
before recovery. Never downgrade the schema or reset the version marker.

A successful database rehearsal does not exercise the production pod's
`require-monori-ledger` init container. After an expansion the predecessor
must pass that check on a cold start, not just keep an existing connection.
For an interrupted expansion, verify the production image digest, immutable
schema request and actual catalog revision together. Check the init container
against the exact expanded revision and confirm a ready `back` EndpointSlice.
Do not accept arbitrary newer schemas or move the version marker backwards.

`prestable` needs its own GitOps key (`PRESTABLE_GITOPS_KEY`), an Argo read
token (`PRESTABLE_ARGO_READ_TOKEN`) and read-only production health access.
Configure a separate expiring `ARGOCD_MONORI_TOKEN` for
`monori-observer` in the main-only `prestable` environment. GitHub does not
share `production-auto` secrets with this job. `prestable-access` checks all
three bindings before migration, without checkout or token permissions. It
checks presence, not token validity. Never widen the stage observer's role.
The production writer also needs read-only Prestable health.
Verify environment rule read permission for the workflow token before cutover.

The Argo stage refresh has a 45-second timeout. Post-soak confirmation and
pre-push verification each retry the complete read-only observation twice
(after 3 and 10 seconds) on timeouts, connection errors or HTTP 502–504.
Each observation checks that the same Release attempt is running, the timer
policy is intact and the latest Prestable deployment is the successful slot
for this run, manifest and candidate. Its observed generation must not change.
Authorization failures, changed replicas and mismatched pins stop promotion.
These probes do not retry failed jobs or replay deployment writes.

At the final pre-push check, confirm the current production deployment ID still
belongs to this run and candidate. Compare the locally prepared Homelab pins
with the verified manifest, but check predecessor health against the still-published
Homelab `main`. A failed deployment record can mean the write never happened.
Inspect GitOps and Argo to determine what is serving. A prior failure does not
block a later release; a changed predecessor or lost slot stops the current one.

1. Inspect the Release run summary, published SHA and `monori-prestable`
   deployment. **Prestable edits are real.** The soak begins after health,
   three image identities and the public revision pass, not at GitOps push.
2. **Stop:** Cancel workflow on that exact Release run before GitOps promotion.
   Verify the final job did not push and Production still serves the predecessor.
   Do not rerun. Cancellation stops this run only. Coordinate with the scheduler
   operator and submit a reviewed forward fix. Functional rejection leaves
   Prestable serving the candidate. A security or data-integrity issue requires
   immediate operator containment instead.
3. **Accelerate:** only an authorized administrator on the verified run may use
   Start all waiting jobs, select only `production-soak`, and record the reason.
   If absent, wait. Never bypass production approval or quality checks. The shortcut
   cannot skip deployment, integrity checks or the current candidate comparison.
4. Check production deployment status and GitOps after the timer. A cancellation
   racing a completed Git push is not a rollback. If the result is unclear,
   pause scheduling with the operator. Never restore user data automatically;
   use a reviewed forward fix or a separately approved [image rollback](hotfix.md#manual-rollback).

### Production route and endpoint verification

All regular releases require an exact `GET /revision.txt` response (the candidate
SHA and one newline) as well as the existing homepage, Argo and GitOps checks.
Rollback can still restore older images without this endpoint. A single
public request cannot prove that all replicas have converged.

From a trusted operator checkout, check the exact successful predecessor
before cutover and the candidate deployment after rollout:

```sh
gh api "repos/alchemmist/monori/deployments/${DEPLOYMENT_ID:?}" |
    python3 scripts/release/audit_endpoints.py /dev/stdin
```

Compare the printed SHA to the intended deployment. The check joins production
EndpointSlices to Pod UIDs, including targets outside Argo ownership. It does
not grant Kubernetes access to Actions or verify deployment status. Block
activation if any serving deployment is outside the rollout plan, even when
its current digest matches. A single sync endpoint does not prove scheduler
exclusivity. Never paste verbose Kubernetes responses into issues.

## Git history and release notes

The December metadata rewrite changed commit IDs, not shipped files. For the
`98a80e3f` deployment only, admission and receipt verification compare both
Git trees against the pinned tree of `278beb53` before using that ancestor for
Quality Graph. The archive manifest and GitOps write checks retain the actual
pinned commit. For notes after `v0.0.10`,
check the immutable tag target and both trees before using `f78656fa` for the
range. Do not retag, reintroduce the old history or generalize these exceptions
to other commits. Other deployments and tags retain normal ancestry checks.

The publisher reads all pages of published GitHub Releases and selects the
highest stable `vMAJOR.MINOR.PATCH`. Drafts, prereleases, tag-only refs and
deployment records never advance the notes baseline. A conflicting next tag
stops publication for inspection; never move it to unblock a run. The upper bound is the checked-out promoted commit, not a later main tip.
The summary uses first-parent PR and direct changes; the attached `CHANGELOG.md`
includes every reachable commit in the range. The summary uses only `muse-auto`
and falls back to deterministic titles if inference is unavailable. Run
`gh workflow run release-access.yml -f probe=notes` on protected main to verify JSON responses for both
direct commits and PRs with the release key, without publishing or accepting fallback.

## Isolated backend image pair

For an additional runtime check, verify the Actions artifact SHA256, then load
both `back.tar` OCI archives in Podman. Preserve each image under a distinct
local name before loading another archive. Compare the predecessor manifest
digest with every serving backend image ID. Use the actual candidate manifest
digest from publication. Run from a reviewed Monori checkout:

```bash
bash scripts/release/rehearse-images.sh /path/to/verified-homelab \
  "$(podman image inspect postgres:15 --format '{{.Id}}')" \
  "$OLD_SHA" "$OLD_DIGEST" "$CANDIDATE_SHA" "$CANDIDATE_DIGEST"
```

The harness won't pull images. It validates immutable local image IDs, OCI
revision labels and architecture before launching a socket-only PostgreSQL
with a fresh volume, no published ports and no container network. Each API
probe runs the image's own Python and dependencies. Only the local disposable
schema owner runs the pinned schema hook. The test removes its database and
socket volume on exit. This is not a bank sync test, a backup restore trial,
or a substitute for Dev E2E and the production migration receipt.

## Remote Chromium diagnostics

Each started PR or Dev shard uploads only `shard-report.json` for seven days,
including after an assertion failure. Artifact names bind the target, run ID,
attempt and shard. The report lists each collected test ID, file, line,
outcome and per-attempt status and duration. Inspect skipped and flaky results
separately. Raw errors, attachments, traces, credentials, test titles and page
contents are not part of this artifact. A report is not deployment evidence:
require both successful shards and the separate fresh rollout observation.
The ordinary remote config discovers `.spec.ts` files, not the private
`.household.ts` suite. Do not mark the latter covered by a remote report.

## Android assets

Under the existing production writer lock, `mobile-plan` uses the publication tag policy and caller SHA after Dev acceptance. For enabled platforms it selects a stable version before migration. No candidate means no mobile build. The publication step recalculates the tag and rejects a different or missing candidate after mobile verification. Do not edit release variables during a train.

`ANDROID_RELEASE=enabled` requires read-only compilation, emulator confirmation and the unsigned APK ID and SHA-256 before migration. The hosted `android-production` environment is used only after production promotion and release creation. Do not bind its secrets to the generated caller. The signed manifest commits the update after anonymous asset checks. See [owner provisioning, failure handling and client contract](../mobile/android/RELEASE.md).

### Admission diagnostics

The admitted Release checks hosted tools and probes the public Dev revision
without credentials. This checks availability, not candidate identity. Warnings
about commissioning reflect only variables visible outside protected
environments. Confirm environment bindings with `release-access.yml`;
only the downstream gate can authorize migration. No approval or candidate is
created by these checks.

## Local iOS checks

The release train neither waits for iOS verification nor publishes IPA files. The former `IOS_VERIFY_RELEASE` variable has no effect. Run the [simulator test](../mobile/ios/Simulator.md), [archive rehearsal](../mobile/ios/RELEASE.md) or [personal packaging](../mobile/ios/PERSONAL.md) locally on a Mac.

## Interrupted migration and skipped jobs

`release-complete` checks direct results even when optional jobs were skipped.
It fails unless migration, Prestable, soak, production, GitHub Release and
every enabled publication succeeded. Do not rerun failed jobs to repair a
missing upload. Only the scheduler can request a [bounded publication retry](quality-graph-migration.md#failure-handling)
before Dev.

If Release stops after a successful PreSync but before promotion, inspect the
live catalog read-only. Compare the serving production images, schema request
and exact Argo hook result. The [migration gate](../scripts/release/migrate.py)
can reuse the existing receipt only with the same production base, matching
request and migrator digest at the applied Homelab commit, unchanged
`server/postgres` tree and healthy predecessor. A mismatch requires investigation;
never delete or overwrite a pending hook to force a rollout. Normal promotion
removes the request atomically with the new image pins.
