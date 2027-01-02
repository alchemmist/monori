# Monori documentation

Choose the narrowest route that answers the question. Nothing is required reading in sequence.

| Starting point | Open |
| --- | --- |
| Shared mobile UI, native bridges and financial writes | [Workspace map](wiki/runtime.md#mobile-workspace) · [Change and test both clients](wiki/changes.md#change-a-mobile-workflow) · [Mobile failures](wiki/symptoms.md#mobile-verification) |
| iOS account access, Simulator and TestFlight | [Session contract](../mobile/ios/README.md) · [Unsigned builds](../mobile/ios/RELEASE.md) |
| Android CI, signing and APK distribution | [Release runbook](../mobile/android/RELEASE.md) |
| A symbol, package, table or flag | [Entity lookup](wiki/entities.md) |
| An error, stale view or unexpected amount | [Symptom lookup](wiki/symptoms.md) |
| How the system fits together | [Runtime boundaries](wiki/runtime.md) · [Budget versus ledger loading](wiki/runtime.md#two-read-paths) · [Write and refresh](wiki/runtime.md#writes-and-invalidation) |
| What to change together | [Change recipes](wiki/changes.md) · [Kernel invariants](../mfk/INVARIANTS.md) · [Decision history](wiki/decisions.md) |
| Run or test | [Getting started](getting-started.md) · [Toolchain](development.md#finance-kernel-toolchain) · [Tests](development.md#test) · [Browser suite](../web/e2e/README.md) |
| Configure or upgrade | [Environment](configuration.md) · [SSO](../README.md#optional-single-sign-on-oidc) · [SQLite model and backups](data-model.md) · [PostgreSQL upgrade](postgres-migration.md) |
| Change an interface | [REST](api.md) · [Recurring payments](api.md#recurring-payments) · [MCP](mcp.md) · [Kernel wire formats](../mfk/README.md) |
| Verify or publish | [Wiki checks](wiki/maintenance.md) · [Quality Graph](quality-graph-migration.md) · [Runner](socrat-runner.md) · [Preview and release gates](development.md#preview-and-release-handoff) · [Staged promotion](release-environments.md#staged-promotion-runbook) · [Hotfix](hotfix.md) · [Rollback](hotfix.md#manual-rollback) |

## Financial workflows

- Plan: [Envelope math and goals](budgeting.md), [accounts, tracking and transfers](accounts.md), [currencies](currencies.md), [dashboard and reports](dashboard-analytics.md).
- Record: [Transactions and SQL filters](transactions.md), [rules](rules.md), [statement and receipt import](importing.md), [workbook migration](migration.md).
- Connect: [Sync support and recovery](sync-history.md), [connector development](connector-guide.md), [offline contracts](development.md#offline-period-connector-contract).

## Evidence, not deployment instructions

- [Fractional amounts in the UI](wiki/fractional-amounts.md): input, rounding, totals and confirmed failures from issue #308.
- [Performance suite](perf/README.md): [baseline](perf/baseline.md), [projection updates](perf/projection-updates.md), [report session reuse](perf/session-reuse.md), [retention and storage](perf/report-retention.md). Measurements are workload-specific.
- [Original bank sync design](bank-sync.md) predates the period API.
- The [issue 824 handoff](handoff-824.md) includes historical assumptions. Check [current workflow definitions](wiki/changes.md#delivery-and-quality) and live issue status. A handoff does not confer authority.
