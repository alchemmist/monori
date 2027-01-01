# Preview and release environments: review baseline

[Issue 824](https://github.com/alchemmist/monori/issues/824) is not enabled.
Keep following the [current review gates](../.agents/skills/ready-to-merge/SKILL.md).
This inventory is for operators, not a workflow or a promotion authorization.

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
Check classic branch protection separately from effective rulesets; the
classic endpoint returned 404 during this audit.

## Observed before cutover

Monori `74d318fa`, Homelab checkout `62a6f5df9`; chart inspection does not
establish live DNS, certificate validity or the revision Argo is serving.

- Main rules require `Quality Graph` (GitHub Actions app 15368), one approval,
  code ownership, last-push approval and resolved threads. Pushes dismiss stale
  reviews. A preview link or admission job cannot replace the aggregate.
- `production`, `production-auto`, `socrat-beta`, `socrat-compute`, `socrat-main`
  and `qg-admission` each restrict deployments to the `main` branch. Only
  `production` has reviewer protection. `copilot` has neither restriction.
  Admin bypass is enabled; no wait timers or dedicated Dev, Prestable or soak
  environments were present. This does not establish operator eligibility.
- `pr-beta-build.yml` signals on same-repo non-draft open, reopen, ready and
  synchronize. `pr-beta.yml` revalidates the workflow run and current head,
  builds and probes a container with disposable Postgres, then uses
  `socrat-beta` to deliver the image. Its native `deploy` record is not a
  per-PR deployment. The stable Kosm link does not attest the running SHA.
  `deploy/beta/start.sh` runs preparation with the Kosm DSN, strips both DB
  variables from loopback sync (8010), then starts the API (8000).
- Playwright defaults to localhost:8078, has no `webServer`, and runs parallel
  Chromium with two CI retries, HTML report, failure screenshots and first
  retry traces. `sync-browser.spec.ts` explicitly gates on a loopback origin;
  changing `E2E_BASE_URL` alone cannot establish remote parity.
- `qg.yaml` and `scripts/release/render.py` generate the scheduled/manual
  train. `github-release.yml` accepts successful first attempts on main,
  checks provenance and uses `workflow_run.head_sha`, not the listener's tip.
  The `monori-production-write` queue covers the entire downstream call,
  maintenance and hotfix promotion. Release jobs suppress implicit deployments. A historical
  `deploy` on `production-auto` is not evidence that production is live.
- `scripts/release/deployment.py` checks the GitOps base or identical target,
  guards against rollback holds and reports `monori-rollout` on `production`
  via API with the candidate ref. Automatic promotion requires
  an enrolled production observer. Reconcile checks current
  health; rollback selects a prior deployment, not a database restore.
- Homelab `deploy/monori/values.yaml` and `charts/monori/templates` configure
  Traefik TLS via cert-manager, ingress to `monori:80`, `monori-back`, a schema
  job and one `monori-sync` with a persistent claim mounted at `/app/data`.
  Sync checks a handoff marker and has bank-specific trust and key wiring.
  A second chart installation must not clone those credentials into Dev or
  mount the same state as a second independent production writer.

## Proposed boundaries for review

1. Keep draft checks independent of preview. For ready heads run fast checks
   then Kosm, revision probes, shared browser jobs and repeat probes alongside
   remaining checks. Start advisory. Before enforcing, change the draft handoff
   in AGENTS and the review skill together so ready-only checks cannot block
   leaving draft. Never pass fork code deployment secrets. Preserve reviewer
   DB edits; stop on migration conflict. Require trusted target discovery,
   isolated provisioning using #822 and HTTPS-only browser access without DB
   credentials. Do not accept PR-provided URLs as deployment metadata.
2. Build once. Serialize Dev migration through result sealing in one reusable
   workflow; queue another reusable workflow for the entire Prestable through
   Production interval, including maintenance in the same exclusion domain.
   Do not nest the old outer lock. Check candidate ancestry and eligibility at
   entry: build completion order is not release order. Re-read production
   values and live digests, not just Homelab HEAD. Stop on drift. Serialize
   `publish.py` tag allocation (highest semantic tag plus bump) with publication;
   parallel builds must not independently choose the next version.
3. Block shared writes pending operator agreement on singleton sync ownership,
   predecessor/candidate read-write rehearsal on synthetic data, and a single bounded migration owner. Verify old Production after migration
   before admitting candidate traffic. Never replay migration at promotion.
   Prestable edits are real. On uncertainty freeze the queue, contain exposure
   with the operator and forward-repair; never automatically restore user data.
4. Use candidate-ref API deployments with one status writer per environment.
   After verified Prestable smoke, gate only the timer job on a secret-free
   `production-soak` (main only, 60 minutes, admin bypass). Keep maintenance
   reviews separate. Recheck veto, slot, predecessor and digests before GitOps
   commit. Cancellation cannot undo that commit. Functional rejection should
   leave Prestable running; block retries until deliberate clearance.

Before enabling, rehearse A/B/C queue retention, out-of-order builds, stale
bases, failure and cancellation at expiry, reruns, bypass permissions and
whether the timer works without an implicit deployment in a disposable repo.
Require a durable veto if cancellation cannot prevent retry. Confirm plan
support, runner capacity, isolated network access, Kosm retention and cleanup,
Argo applications, DNS/TLS and host-specific auth with infrastructure owners.
No timer shortcut or stop procedure is operational yet.

## Remote E2E evidence contract (not yet enforced)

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
both successful shards and acceptance. Isolated provisioning,
network restrictions and graph wiring are still prerequisites for remote runs.
Local `make t-e2e` remains independent.

## Dev gate activation (off until infrastructure validation)

The publisher archives `images.json` and `release.json` once per attempt.
The latter binds the source SHA, predecessor, train and archive IDs, archive
digest, publisher run/attempt and per-role image digests. Both Dev and the
production job fetch that artifact by numeric ID. Neither reads rolling tags.

Leave `MONORI_DEV_GATE` **unset** during rollout. Automatic production
promotion is blocked until both gates are enabled and all deployment stages succeed on
the same attempt as publication. Only failed pre-Dev publication is retryable. Missing flags never restore direct promotion. Maintenance
remains separately protected. When infrastructure
owners have verified [Dev prerequisites](https://github.com/alchemmist/homelab/blob/main/deploy/monori/stages/README.md),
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
Do not enable on an older queued candidate. Confirm all of this with a
non-production operator before setting the variable to `enabled`.

`release-dev.yml` locks Dev from the GitOps update through collection of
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
Do not change the flag during a release. The wider release mutex remains
until the separate downstream lock, veto and migration contract are proven.
`Rehearse release queue` uses a separate, secret-free, 60-minute rehearsal
environment and never writes to the actual deployment applications.

For a reversible production incident, see the [hotfix runbook](hotfix.md).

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

## Staged promotion runbook (not activated)

Full Release checks commissioning immediately after admission and before the
quality graph. The `commissioning` job runs without checkout or token permissions;
it checks `MONORI_STAGED` and the existing pair against the admitted production
base and candidate, not an archive that does not exist yet. A red preflight is
not a SQL failure. The later write job must independently recheck the pair,
archive evidence and lease. Do not retry an old workflow to pick up new guards.

The Dev CLI observer restarts a complete read-only sample up to twice after a connection timeout, reset or HTTP 502/503/504. No partial pod observations are reused. Authorization, certificate and identity errors fail immediately. A failed acceptance is not permission to rerun a deployment write.

To qualify an image without commissioning pg-common, dispatch **Release** on
protected `main` with `operation=dev` (`gh workflow run github-release.yml
--ref main -f operation=dev`). This still claims the train, runs the checks,
publishes immutable images and runs browser acceptance only on the TLS Dev
host. It cannot enter downstream or production maintenance. A successful Dev
run is not a production recovery source. Admission checks its completed job
results before looking at earlier leases. If those results are ambiguous, stop
and inspect Actions rather than deleting the lease. A later full release must
repeat verification and Dev: there is no cross-run authorization to resume.
Revert the preflight change only after all Dev-only leases are accounted for;
older coordinators interpret successful runs as production promotions.

The `production-soak` environment is a secret-free timer restricted to the
`main` branch, with a 60-minute wait and administrator bypass. It does not
replace the `production` maintenance approval. The stage must not be enabled
until the shared-DB sequence, account admission, single sync
owner and reachable real-data smoke route are reviewed. Keep `MONORI_STAGED`
unset until that review and the verified Dev gate. After Dev acceptance, the
`migrate` job owns the shared schema under `monori-production-write`. It uses
`production-auto`, the existing production GitOps writer and read-only Argo
observers for production and Prestable. It rejects unreconciled hotfixes, missing
Prestable enrollment, stale manifests and missing pair evidence before writing.

For first activation only, the operator must also record `"commission_prestable": true`
in the same short-lived, pair-specific `deploy/monori/stages/compatibility.json`
after reviewing shared writes, dedicated credentials, PostgreSQL policy, DNS/TLS,
OIDC subject mapping and sole sync ownership. The migration job validates the
proposed stage values **before** submitting the schema request. After migration,
Prestable rechecks approval and commits `internalOnly: false` in the same change
as all three verified Harbor digests. Never flip that flag on the baseline alone.

The job commits only `charts/monori/files/release-schema.json` to Homelab. Argo
runs `monori-schema` as a production PreSync Job with the verified candidate
backend digest; the database credential stays in Kubernetes. The job waits for
that exact commit and hook image, then verifies predecessor images and health
before Prestable can start. Promotion removes the request. A new migration will not overwrite a
pending request, even with another approved pair. Reconcile the original hook
and catalog first; leave the compatible migrator pinned during soak. Shared
write checks require the latest lease to belong to the same full release and
attempt, not a Dev-only dispatch. The normal PreSync
revision check does not replay applied SQL. A cancellation after Git push does
not undo a schema change. Inspect Argo, the request and actual database revision
before recovery. Never downgrade the schema or reset the version marker.

Run `scripts/release/rehearse-schema.sh <full-predecessor-sha> <homelab-checkout>`
from an isolated checkout of the exact candidate. Prepare separate locked Python
environments in both checkouts. Set `PREDECESSOR_PYTHON` and `CANDIDATE_PYTHON`
to the corresponding absolute interpreter paths (each defaults to the current
checkout's `.venv/bin/python`). Do not reuse the candidate environment for an
older incompatible MCP API. PostgreSQL tools must be on PATH.

The harness starts a temporary Unix-socket-only cluster. It exercises a real
lock timeout, runs the pinned PreSync upgrader twice in separate transactions,
checks transactional DDL rollback on an intentionally invalid synthetic next
migration and requires downgrade refusal. The predecessor stays running across the upgrade with a live runtime
connection. The candidate edits a historical row and the predecessor edits
candidate metadata while both API sessions are active. Synthetic SQL fixtures
exercise zero and nonzero storage (not a production conversion writer). The
probe checks preservation, rollback, a second user, budget/snapshot cursor
agreement and a restarted predecessor writing on the expanded schema. Keep
conversion writes disabled while older processes can change amounts without
invalidating cached conversions. Both harnesses use the same overlap checks.
This source-level rehearsal does not prove container identity, sync ownership,
production restore readiness or authorization to write compatibility evidence.

When enrolled, `MONORI_DEV_GATE` and `MONORI_STAGED` must both be `enabled`.
The reviewed predecessor and candidate must match `MONORI_COMPATIBLE_PAIR`
(`<40-char-base>:<40-char-candidate>`). This is a conservative per-pair stop,
not automated evidence of migration safety. `prestable` needs its own GitOps
key, an Argo read token (`PRESTABLE_ARGO_READ_TOKEN`) and read-only production
health access. Configure a separate expiring `ARGOCD_MONORI_TOKEN` for
`monori-observer` in the main-only `prestable` environment. GitHub does not
share `production-auto` secrets with this job. `prestable-access` checks all
three bindings before migration, without checkout or token permissions. It
checks presence, not token validity. Never widen the stage observer's role.
The production writer also needs read-only Prestable health.
Verify environment rule read permission for the workflow token before cutover.
Dev owns `monori-release-dev` through browser acceptance. Only then does
`release-downstream.yml` acquire the shared write slot through Prestable,
soak, production verification and release publication. Manual notes use the
same slot. The train coordinator still defers admission during an active
release: separate locks alone do not prove concurrent candidate eligibility.
A changed predecessor still blocks promotion rather than reusing old evidence.
The Argo stage refresh has a 45-second timeout. Post-soak confirmation and
pre-push verification each retry the complete read-only observation twice
(after 3 and 10 seconds) on timeouts, connection errors or HTTP 502–504.
Each retry checks the lease, evidence and slot again. Authorization failures,
changed replicas and mismatched pins stop promotion. No deployment write is
replayed by this retry policy.

At the final pre-push check the local Homelab commit already contains the
candidate. Compare those pins with the verified manifest, but check predecessor
health against the still-published Homelab `main`. A failure before push can
leave a failed GitHub deployment without changing the serving revision. Confirm
GitOps and Argo before reconciling; do not retry an already consumed slot.

1. Inspect the Release run summary, published SHA and `monori-prestable`
   deployment. **Prestable edits are real.** The soak begins after health,
   three image identities and the public revision pass, not at GitOps push.
2. **Stop:** Cancel workflow on that exact Release run before GitOps promotion.
   Verify the final job did not push and Production still serves the predecessor.
   Do not rerun. Under the exclusive release lock, creating the Prestable
   deployment consumes the SHA before any GitOps write. A retry of publication may
   enter Prestable for the first time only on the attempt that sealed its manifest. A subsequent Release
   run for that SHA is refused even if the original status is pending, failed,
   inactive or missing. Preserve deployment history. A cancellation before
   deployment creation consumes no slot. Submit a reviewed forward fix with a
   new SHA instead of deleting records or retrying the original. Record the veto
   and remove the candidate from compatibility approval before further admission.
   Functional rejection leaves Prestable serving the candidate. A security or
   data-integrity issue requires immediate operator containment instead.
3. **Accelerate:** only an authorized administrator on the verified run may use
   Start all waiting jobs, select only `production-soak`, and record the reason.
   If absent, wait. Never bypass maintenance or quality checks. The shortcut
   cannot skip deployment, integrity checks or the current candidate comparison.
4. Check production deployment status and GitOps after the timer. A cancellation
   racing a completed Git push is not a rollback. Freeze further admissions on
   uncertainty. Never restore user data automatically; use a reviewed forward
   fix or a separately approved compatible image rollback.

### Release compatibility evidence

Before a staged rollout, review the exact two-version rehearsal, sync ownership
and live predecessor health. Record the non-secret result in the reviewed
Homelab `deploy/monori/stages/compatibility.json` with `cluster` set to
`postgres/pg-common`, `predecessor`, `candidate`, `archive_digest`, `operator`,
`compatibility_report`, `reviewed_utc` and `expires_utc`. Only set `two_version_rw`,
`sync_handoff` and `predecessor_healthy` to true after verifying them. The only
accepted `sync_owner` is `production`. The time window cannot exceed four hours.
The workflow checks the evidence before Prestable and again at promotion.
Backup and restore work is tracked separately in Homelab, not as a release gate.

### Production route and endpoint verification

Automatic releases require an exact `GET /revision.txt` response (the candidate
SHA and one newline) as well as the existing homepage, Argo and GitOps checks.
Maintenance can still restore older images without this endpoint. A single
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

## Recover a missing registry publication

A successful train with no matching production deployment holds the next train.
For an original successful latest train, the integrated watchdog waits five
minutes for GitHub event delivery. Until the train is 24 hours old it may request
immutable registry recovery on a confirmed baseline with no active hotfix. An
existing matching Release or recovery run, even cancelled, suppresses dispatch.
Recovery cannot promote or clear the hold. Check the watchdog summary, the exact
train and the Release run history before intervening.
For a missing handoff only, dispatch `github-release.yml` on protected `main`
with `operation=recover-images` and `train_id` set to the original run ID.
The publisher rechecks the latest lease, first attempt, jobs, GitOps predecessor,
graph receipt and archive digest. It writes SHA tags and the release manifest,
not rolling tags, deployments, notes or a new admission. This does not resolve
a production hold. Never clear a lease or enable a stage to rescue an old run.

## Release history boundary

The December metadata rewrite changed commit IDs, not shipped files. For the
`98a80e3f` deployment only, admission and receipt verification compare both
Git trees against the pinned tree of `278beb53` before using that ancestor for
Quality Graph. The separate `deployed` output, operator pair, archive manifest
and GitOps checks retain the actual live commit. For notes after `v0.0.10`,
check the immutable tag target and both trees before using `f78656fa` for the
range. Do not retag, reintroduce the old history or generalize these exceptions
to other commits. Other deployments and tags retain normal ancestry checks.

The publisher reads all pages of published GitHub Releases and selects the
highest stable `vMAJOR.MINOR.PATCH`. Drafts, prereleases, tag-only refs, hotfix
deployments and reconciliation records never advance the notes baseline. A
conflicting next tag stops publication for inspection; never move it to unblock
a run. The upper bound is the checked-out promoted commit, not a later main tip.
The summary uses first-parent PR and direct changes; the attached `CHANGELOG.md`
includes every reachable commit in the range. The summary uses only `muse-auto`
and falls back to deterministic titles if inference is unavailable. Run
`release-notes-probe.yml` on protected main to verify JSON responses for both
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
or a substitute for deployment and compatibility receipts.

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
about commissioning and pair approval reflect only variables visible outside
protected environments. Confirm environment bindings with `release-access.yml`;
only the downstream gate can authorize migration. No approval or candidate is
created by these checks.

## iOS release verification

`IOS_VERIFY_RELEASE=enabled` is an optional repository variable, not a TestFlight switch. It requires the [authenticated simulator test](../mobile/ios/Simulator.md) and an [unsigned ARM64 archive](../mobile/ios/RELEASE.md) for the candidate version before migration. The two platform workflows can run concurrently without deployment or signing secrets. A missing build confirmation blocks migration. The release caller also runs [personal packaging](../.github/workflows/ios-personal.yml) on an independent Mac, requires an immutable artifact ID and digest, then appends the unsigned IPA and SHA-256 file after promotion. Both downloads must match anonymously. See [installation and limitations](../mobile/ios/PERSONAL.md). No App Store credentials are required or consumed.

## Interrupted migration and skipped jobs

The downstream chain checks direct results explicitly even when optional ancestors were skipped. `release-complete` fails unless migration, Prestable, soak, production, GitHub Release and every enabled publication succeeded. Do not retry the whole production train to repair a missing upload.

If a lease stopped **after** a successful PreSync but before promotion, first reconcile the serving production images and inspect the live catalog read-only. Only a reviewed compatibility record for the new archive may include `applied_schema` with the exact existing `request`, original Homelab `commit`, `tree` (Git tree ID for `server/postgres`) and `catalog_verified: true`. The [migration gate](../scripts/release/migrate.py) checks the reconciled lease, prior trusted workflow, unchanged migration tree, exact successful Argo hook and serving images. It does not write another request. A mismatch requires investigation; never delete or overwrite a pending hook to force a rollout. Normal promotion removes the request atomically with the new image pins.
