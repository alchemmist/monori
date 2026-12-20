## PostgreSQL opt-in (schema 0037)

`MONORI_DATABASE_URL` selects PostgreSQL. Without it, existing SQLite deployments are unchanged. Keep the data volume and existing authentication/encryption secrets. Use TLS verify-full in production. Do not run with two different databases accepting writes. `scripts/import_postgres_0021.py` expects an empty dedicated database, not an existing schema: it imports once, compares typed row multisets and financial receipts and commits atomically. Provision the financial app separately, with only namespace-scoped network access; do not grant cluster-level privileges.

Validation: `scripts/pgtests/run.sh` exercises the application integration suite on a private PostgreSQL cluster; the original SQLite suite remains in place. The admin SQL console uses a separate MONORI_CONSOLE_DATABASE_URL login, a bounded PostgreSQL statement parser, read-only read transactions, write confirmation/dry runs, scratch-table DDL, capped results, server-side timeouts and an audit event. Use PostgreSQL syntax. Cluster administration, arbitrary functions and DDL against application tables are intentionally outside the console. Never grant the console login database ownership or membership in the application role.

In the isolated production-data rehearsal all 16 tables matched and account totals, transactions and both transfer legs compared equal. No production switch is implied by an application commit. Once writes begin on PostgreSQL, rolling back to the old SQLite file would lose newer transactions.

The importer preserves SQLite revisions 0021–0037. An existing PostgreSQL deployment must apply each pending numbered SQL migration in order before the updated app starts. The backend image declares the target in `server/postgres/revision`; `grants/0023.sql` grants the runtime role access to reconciliation receipts. Apply `0024_sync_coverage.sql` and `grants/0024.sql` for verified sync observations and binding invalidation. Apply `0025_sync_receipts.sql` and `grants/0025.sql` for manual sync delivery receipts. Apply `0026_sync_sources.sql` and `grants/0026.sql` to fence stale source bindings. Apply `0027_sync_requests.sql` and `grants/0027.sql` for keyed manual retries. Apply `0028_sync_leases.sql` and `grants/0028.sql` for manual sync ownership. Apply `0029_sync_runs.sql` and `grants/0029.sql` for durable manual progress. Apply `0030_sync_windows.sql` and `grants/0030.sql` for bounded range checkpoints. Apply `0031_sync_schedules.sql` and `grants/0031.sql` for opt-in schedules. Apply `0032_sync_retries.sql` and `grants/0032.sql` for per-slot retry budgets. Apply `0033_category_sign.sql` to enforce category direction on new assignments without rewriting historical data. Apply `0034_mcp_tokens.sql` and `grants/0034.sql` for MCP access. Apply `0035_transaction_links.sql` and `grants/0035.sql` for UUIDv7 identifiers and private transaction links. Apply `0036_bank_operation.sql` for bank references, then `0037_refund_parts.sql` for split refund targets. Leave scheduling disabled on transferred or restored databases until consent is reviewed. Drain all old API workers before upgrading; old binaries do not check leases. The 0021 baseline is unchanged. History begins at deployment; older adjustment rows are not reconstructed.

## Rehearse revision 0037

With local PostgreSQL binaries and the project toolchain installed, run:

```sh
export PATH="$(pg_config --bindir):$PATH"
bash scripts/pgtests/run.sh -k 'test_refund_upgrade or test_financial_writes or test_refund_part or test_mcp_split'
```

The tests use a disposable Unix-socket cluster, not a configured database. They import a populated 0036 ledger, apply `0037_refund_parts.sql` in place and link a later credit through the application. A second path imports a populated 0037 ledger with that link already present. Both must keep the original whole-purchase link and distinguish two equal allocations by UID. A January expense of 8.00 after economic netting coexists with January envelope activity of 7.00 for Food and 4.00 for Books: the February credit reduces the original purchase cost without restoring January's envelope.

Back up the ledger before migration. SQLite downgrade to 0036 refuses to discard part links. For PostgreSQL, do not drop the column to roll back: restore a consistent pre-upgrade backup before accepting new writes or reconcile later writes separately.
