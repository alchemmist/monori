# Decisions reconstructed from merged changes

These are implemented choices, not a claim of formal ADR approval. Commit subjects and diffs establish the transitions; where no rationale was recorded, the consequences below are not claims about intent. Use [runtime contracts](runtime.md) for current behavior.

## Workbook admission precedes parsing

`6c161f3b` removed the old nginx and backend size caps. **Superseded for workbook migration:** [shared limits](../configuration.md#workbook-upload-limits) allow multipart overhead but bound the file separately. [Archive preflight](../../server/app/workbook/limits.py) checks expanded sizes and grid spans before openpyxl allocates cells; the compressed size alone cannot bound that work.

## Ownership is not registration order

`2d1199df` introduced per-user scoping with first-registrant adoption. **Superseded in part:** `41b2f2a6` removed the reassignment and changed the [auth regression](../../server/tests/integration/test_auth.py). A new account cannot establish who owns old financial records. Preserve explicit [operator mapping](../configuration.md#existing-installations-and-unowned-data); do not reinstate automatic adoption during schema migration.

## Match occurrences, not unique purchases

`e5dd4316` scoped the digest to an account to avoid cross-account collisions. `45665fec` and `9d5662ba` changed settlement and replay handling; `0713dbee` separated matching from persistence. **Current:** [statement multiplicity](../importing.md#deduplication) allows identical real purchases. [Migration 0045](../../server/postgres/0045_import_identity.sql) retains the identity available at upgrade, not a reconstruction of earlier moves. A uniqueness constraint on the current digest would lose legitimate entries.

[Manual create retries](../api.md#retrying-financial-creates) use a separate user-supplied UUID, not the transaction digest. [Receipt tests](../../server/tests/integration/test_financial_create.py) distinguish deliberate identical purchases from concurrent retries and verify that deletion cannot turn a retry into a new purchase.

## A projection is not a page

`9bff5a25` introduced atomic native budget projections without waiting for transaction pages. `bfbf4cc5` seeded the separate Rust ledger directly from binary snapshots; `58a1f181` fenced windows with owner revisions. **Current:** [two read paths](runtime.md#two-read-paths) trade wire and cache complexity for earlier rendering. Preserve [parity](../../mfk/README.md) and the [hidden transfer regression](../../server/tests/integration/test_transfers.py) from `9d3fc2e3` when optimizing projections. Timing evidence lives in [performance records](../perf/README.md), not in the protocol.

## Schema delivery precedes writable promotion

`34b0a891` packaged numbered PostgreSQL migrations for installed fixtures. `66cee6f6` separated migration verification from Prestable. **Implemented gate:** [Release workflow](../../.github/workflows/github-release.yml) requires the migration job before Prestable. Shipping an image is not evidence that the target schema is installed, nor does the workflow file prove live activation. See [delivery verification](changes.md#delivery-and-quality).

## Release scheduling and deployment safety

The scheduler chooses when to request [Release](../quality-graph-migration.md#production-release). Every request follows one path with mandatory [Dev E2E](../release-environments.md#dev-gate). A failed deployment record cannot tell whether a GitOps push took effect. Use production pins for the diff and write checks, then verify live health and the current slot before promotion. [Hotfix and rollback](../hotfix.md) are separate approved workflows, not release stages. See [admission](../../scripts/release/train.py) and [promotion guards](../../scripts/release/soak.py).

## One mobile workspace, separate trust boundaries

[Shared workspace #917](https://github.com/alchemmist/monori/pull/917) and [Simulator Demo #922](https://github.com/alchemmist/monori/pull/922) are historical baselines. **Superseded:** iOS is no longer a Demo-only adapter or an unlinked Swift package. `d85b192a` added the [linked native path](runtime.md#ios-transport), optional enrollment and server-side financial create receipts. Demo remains offline by document isolation. A new platform capability belongs in the adapter contract, not a second store or financial engine.

`317cbacc` extended automated iOS verification and changed [Android verification](../../.github/workflows/android.yml). Hosted macOS capacity delays subsequently led to moving iOS verification and packaging out of CI and releases. A merged implementation or successful build does not establish biometric, APNs or TestFlight readiness. See [current checks](changes.md#change-a-mobile-workflow).
