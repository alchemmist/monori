## PostgreSQL opt-in (schema 0044)

`MONORI_DATABASE_URL` selects PostgreSQL. Without it, existing SQLite deployments are unchanged. Keep the data volume and existing authentication/encryption secrets. Use TLS verify-full in production. Do not run with two different databases accepting writes. `scripts/import_postgres_0021.py` expects an empty dedicated database, not an existing schema: it imports once, compares typed row multisets and financial receipts and commits atomically. Provision the financial app separately, with only namespace-scoped network access; do not grant cluster-level privileges.

Validation: `scripts/pgtests/run.sh` exercises the application integration suite on a private PostgreSQL cluster; the original SQLite suite remains in place. The admin SQL console uses a separate MONORI_CONSOLE_DATABASE_URL login, a bounded PostgreSQL statement parser, read-only read transactions, write confirmation/dry runs, scratch-table DDL, capped results, server-side timeouts and an audit event. Use PostgreSQL syntax. Cluster administration, arbitrary functions and DDL against application tables are intentionally outside the console. Never grant the console login database ownership or membership in the application role.

In the isolated production-data rehearsal all 16 tables matched and account totals, transactions and both transfer legs compared equal. No production switch is implied by an application commit. Once writes begin on PostgreSQL, rolling back to the old SQLite file would lose newer transactions.

The importer preserves SQLite revisions 0021–0044. An existing PostgreSQL deployment must apply each pending numbered SQL migration in order before the updated app starts. The backend image declares the target in `server/postgres/revision`; `grants/0023.sql` grants the runtime role access to reconciliation receipts. Apply `0024_sync_coverage.sql` and `grants/0024.sql` for verified sync observations and binding invalidation. Apply `0025_sync_receipts.sql` and `grants/0025.sql` for manual sync delivery receipts. Apply `0026_sync_sources.sql` and `grants/0026.sql` to fence stale source bindings. Apply `0027_sync_requests.sql` and `grants/0027.sql` for keyed manual retries. Apply `0028_sync_leases.sql` and `grants/0028.sql` for manual sync ownership. Apply `0029_sync_runs.sql` and `grants/0029.sql` for durable manual progress. Apply `0030_sync_windows.sql` and `grants/0030.sql` for bounded range checkpoints. Apply `0031_sync_schedules.sql` and `grants/0031.sql` for opt-in schedules. Apply `0032_sync_retries.sql` and `grants/0032.sql` for per-slot retry budgets. Apply `0033_category_sign.sql` to enforce category direction on new assignments without rewriting historical data. Apply `0034_mcp_tokens.sql` and `grants/0034.sql` for MCP access. Apply `0035_transaction_links.sql` and `grants/0035.sql` for UUIDv7 identifiers and private transaction links. Apply `0036_bank_operation.sql` for bank references, then `0037_refund_parts.sql` for split refund targets. Apply `0038_transaction_metadata.sql`, then `0039_transaction_rules.sql` and `grants/0039.sql` for ordered category rules. Apply `0040_announcements.sql` and then `grants/0040.sql` before starting the API so the runtime role can publish announcements and access inboxes. Apply `0041_dashboard_layouts.sql` and `grants/0041.sql` for dashboard layouts. Apply `0042_ledger_revision.sql` for transactional per-user ledger revisions, then `0043_tracking_accounts.sql` for the independent `accounts.off_budget` flag (default 0). Apply `0044_fns_receipts.sql` and `grants/0044.sql` for FNS receipt links. Leave scheduling disabled on transferred or restored databases until consent is reviewed. Drain all old API workers before upgrading; old binaries do not check leases. The 0021 baseline is unchanged. History begins at deployment; older adjustment rows are not reconstructed.

Complete migrations and grants first, then deploy the updated API before the web client. If the client reaches an older API, layout editing stays disabled until the API is updated and the user selects Retry.

### Upgrading from 0042 and recovering from a failed deployment

1. Stop all writers, including sync workers. Take a consistent 0042 backup and test restoring it to an isolated database. Verify `SELECT version_num FROM alembic_version` returns `0042`, compare ledger counts and account balances, and smoke-test the old application there with sync disabled.
2. Upgrade the live database with writes still paused. Verify revision `0044`, confirm `SELECT count(*) FROM accounts WHERE off_budget <> 0` returns zero and compare balances before reopening writes.
3. If startup fails **before writes resume**, restore the verified 0042 backup and restart the matching 0042 application. Restarting the old image alone is insufficient on either backend. For SQLite, [back up receipt decisions before downgrading to 0043](importing.md#sqlite-rollback-across-revision-0044). Downgrade to 0042 only while no account is off budget.
4. **After accepting writes**, stop writers and preserve the current database. Roll forward with a compatible 0044 build. Do not drop the flag, edit the revision marker, or overwrite later transactions with the old backup. If recovery requires a restore, reconcile all later writes and off-budget balances separately before reopening access.

### Earlier revisions

Back up dashboard layouts before rollback. SQLite refuses to downgrade to 0040 while any rows remain. Archive and verify them before removal, then restore them after re-upgrading and before starting the API so stale browser layouts cannot be imported instead.

## Rehearse revisions 0037 through 0041

With local PostgreSQL binaries and the project toolchain installed, run:

```sh
export PATH="$(pg_config --bindir):$PATH"
bash scripts/pgtests/run.sh -k 'test_refund_upgrade or test_financial_writes or test_refund_part or test_mcp_split'
```

The tests use a disposable Unix-socket cluster, not a configured database. They import a populated 0036 ledger, apply `0037_refund_parts.sql` and `0038_transaction_metadata.sql` in place and link a later credit through the application. A second path imports a populated 0037 ledger with that link already present and upgrades it to 0038. A third imports 0038 directly, including the transaction currency and masked card suffix. The fourth imports 0039 directly. All four must keep the original whole-purchase link and distinguish two equal allocations by UID. Both January budget activity and economic spending total 8.00: 7.00 for Food and 1.00 for Books. The February credit reduces only the targeted Books allocation.

Back up the ledger before migration. SQLite downgrade to 0036 refuses to discard part links. For PostgreSQL, do not drop the column to roll back: restore a consistent pre-upgrade backup before accepting new writes or reconcile later writes separately.
