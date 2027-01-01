## PostgreSQL opt-in (schema 0052)

`MONORI_DATABASE_URL` selects PostgreSQL. Without it, existing SQLite deployments are unchanged. Keep the data volume and existing authentication/encryption secrets. Use TLS verify-full in production. Do not run with two different databases accepting writes. `scripts/import_postgres_0021.py` expects an empty dedicated database, not an existing schema: it imports once, compares typed row multisets and financial receipts and commits atomically. Provision the financial app separately, with only namespace-scoped network access; do not grant cluster-level privileges.

Validation: `scripts/pgtests/run.sh` exercises the application integration suite on a private PostgreSQL cluster; the original SQLite suite remains in place. The admin SQL console uses a separate MONORI_CONSOLE_DATABASE_URL login, a bounded PostgreSQL statement parser, read-only read transactions, write confirmation/dry runs, scratch-table DDL, capped results, server-side timeouts and an audit event. Use PostgreSQL syntax. Cluster administration, arbitrary functions and DDL against application tables are intentionally outside the console. Never grant the console login database ownership or membership in the application role.

In the isolated production-data rehearsal all 16 tables matched and account totals, transactions and both transfer legs compared equal. No production switch is implied by an application commit. Once writes begin on PostgreSQL, rolling back to the old SQLite file would lose newer transactions.

The importer preserves SQLite revisions 0021–0052. An existing PostgreSQL deployment must apply each pending numbered SQL migration in order before the updated app starts. The backend image declares the target in `server/postgres/revision`; `grants/0023.sql` grants the runtime role access to reconciliation receipts. Apply `0024_sync_coverage.sql` and `grants/0024.sql` for verified sync observations and binding invalidation. Apply `0025_sync_receipts.sql` and `grants/0025.sql` for manual sync delivery receipts. Apply `0026_sync_sources.sql` and `grants/0026.sql` to fence stale source bindings. Apply `0027_sync_requests.sql` and `grants/0027.sql` for keyed manual retries. Apply `0028_sync_leases.sql` and `grants/0028.sql` for manual sync ownership. Apply `0029_sync_runs.sql` and `grants/0029.sql` for durable manual progress. Apply `0030_sync_windows.sql` and `grants/0030.sql` for bounded range checkpoints. Apply `0031_sync_schedules.sql` and `grants/0031.sql` for opt-in schedules. Apply `0032_sync_retries.sql` and `grants/0032.sql` for per-slot retry budgets. Apply `0033_category_sign.sql` to enforce category direction on new assignments without rewriting historical data. Apply `0034_mcp_tokens.sql` and `grants/0034.sql` for MCP access. Apply `0035_transaction_links.sql` and `grants/0035.sql` for UUIDv7 identifiers and private transaction links. Apply `0036_bank_operation.sql` for bank references, then `0037_refund_parts.sql` for split refund targets. Apply `0038_transaction_metadata.sql`, then `0039_transaction_rules.sql` and `grants/0039.sql` for ordered category rules. Apply `0040_announcements.sql` and then `grants/0040.sql` before starting the API so the runtime role can publish announcements and access inboxes. Apply `0041_dashboard_layouts.sql` and `grants/0041.sql` for dashboard layouts. Apply `0042_ledger_revision.sql` for transactional per-user ledger revisions, then `0043_tracking_accounts.sql` for the independent `accounts.off_budget` flag (default 0). Apply `0044_fns_receipts.sql` and `grants/0044.sql` for FNS receipt links. Apply `0045_import_identity.sql` to preserve CSV deduplication keys. Existing imports use their current account and hash; earlier moves cannot be reconstructed. Apply `0046_uncategorized_transfers.sql` to clear live transfer categories while preserving the original categories saved for splitting. Leave scheduling disabled on transferred or restored databases until consent is reviewed. Drain all old API workers before upgrading; old binaries do not check leases. The 0021 baseline is unchanged. History begins at deployment; older adjustment rows are not reconstructed.

Apply `0047_exchange_rates.sql` once at 0046 and then `grants/0047.sql`. The migration locks the revision table and applies the schema and version change atomically. After an interrupted connection, check the revision before retrying: retry only at 0046, skip the migration at 0047 or 0048, and investigate any other revision or unexpected pre-existing objects. After applying 0047, verify that `monori_app` has SELECT, INSERT and UPDATE but not DELETE on `exchange_rates`. This step only adds storage. On an upgrade from 0046, check that the table is empty, every `users.base_currency` is `RUB`, and balances, transaction metadata, import hashes and saved transfer categories are unchanged. No rate download or conversion is enabled.

For a SQLite copy already at 0047 or later, the importer preserves reporting preferences and compares both signed 64-bit integer components of every [RUB quote](data-model.md#exchange_rates) without floating-point conversion. Apply the grant even when no schema upgrade is pending. Before downgrading SQLite to 0046, archive any quotes and non-default preferences; the downgrade refuses to proceed unless the table is empty and all preferences are `RUB`.

At 0047, apply `0048_recurring_transactions.sql`, then `grants/0048.sql` (also required after importing 0048 or later). Verify revision `0048` before the next migration. On upgrade, `users.time_zone` defaults to `UTC`; `recurring_occurrences.reminder_snapshot` stores optional JSON text. Leave `MONORI_RECURRING` unset until the [recurring payment rollout](data-model.md#recurring_transactions-and-recurring_occurrences) is complete. SQLite downgrade to 0047 requires archiving and removing schedules and occurrences and resetting all time zones to `UTC`.

### Transaction amount storage (0049)

Apply `0049_transaction_amounts.sql` once at 0048. Existing table grants cover
both new columns. In a combined upgrade, the migration checks pending deferred
constraints (including 0045 import identities) before altering `transactions`.
The lock, schema and revision change are atomic. After an interruption retry
only at 0048 with neither column present. At 0049 verify both columns are
nullable signed `BIGINT` with no default. Investigate any other state before proceeding.
On an upgrade (not a copy already at 0049), this must return zero:

```sql
SELECT count(*) FROM transactions
WHERE base_amount IS NOT NULL OR actual_account_amount IS NOT NULL;
```

Compare ledger metadata, import fingerprints, balances and quotes with the
backup. A 0049 SQLite copy preserves both columns exactly, including negative
expenses, positive credits, explicit zero and NULL.
Do not populate or consume these [amounts](data-model.md#transactions) in the
application yet. The [read-only preflight](currencies.md#read-only-historical-valuation-preflight)
checks a copy without changing either column. The separate
[backfill rehearsal](currencies.md#offline-reporting-backfill-rehearsal) can
change only a disposable, fenced clone; never promote its results.
SQLite refuses a downgrade to 0048 while either column contains any value.
For PostgreSQL roll back an uncommitted migration or restore the verified
pre-upgrade backup before reopening writes. After writes resume, roll forward.

### Push storage (0050)

With writers stopped at 0049, apply `0050_push.sql` once, then `grants/0050.sql`
(also required after importing 0050 or later). The migration locks the version row's
table and adds two tables with cascading references, not a financial backfill.
Verify revision `0050`, SELECT/INSERT/UPDATE/DELETE for `monori_app` on both
`push_devices` and `push_outbox`, and zero rows on an upgrade. If interrupted,
retry only at 0049 with neither table present; investigate unexpected objects.
Keep push disabled on copies and restores: registrations may no longer reflect
consent. Revoke stale registrations and require fresh opt-in before enabling
alerts. Preserve the encryption key separately. For rollback leave additive tables
in place and disable delivery. SQLite downgrade to 0049 requires deliberately
revoking all registrations, which also removes queued work.

### Financial create receipts (0051)

With writers stopped at 0050, apply `0051_financial_create_receipts.sql` once,
then `grants/0051.sql` (also after importing 0051 or later). Verify revision `0051`
and SELECT/INSERT for `monori_app` on `financial_create_receipts`. The migration
locks the version table and starts empty; the importer preserves existing receipts.
After interruption retry only at 0050 with no receipt table. Investigate any
unexpected objects. Upgrade every API worker before clients rely on
[keyed retries](api.md#retrying-financial-creates): older workers ignore the key.
Once keyed writes start, preserve the receipts with the ledger and roll forward.

### Onboarding progress (0052)

At 0051 apply `0052_onboarding_progress.sql` once, then `grants/0052.sql`.
After importing a 0052 SQLite copy, apply only the grant for this step.
Verify revision `0052` and `monori_app` SELECT, INSERT and UPDATE access to
`onboarding_progress`. An upgrade starts with an empty table; a 0052 copy
preserves each user's revision and progress. The migration is required even
when `MONORI_ONBOARDING` is unset. If interrupted, retry only at 0051 with
no progress table. At 0052 verify the table and grants rather than replaying
the migration. Disable the flag to stop progress writes without losing them.

Complete migrations and grants first. Deploy the API with its native kernel and the matching web bundle together while access is paused. Both must use MFKB v3 (`03 04`); a stale WASM decoder rejects new budget packets. Ask users to reload open tabs when access resumes.

Update independent API clients before resuming writes. Omit `categoryId` entirely (even when null) from requests to `POST /api/transfers`, `POST /api/transfers/link` and `POST /api/transfers/from-transaction/{transaction_id}`. These endpoints reject the old field with HTTP 422. Transfers no longer accept a budget category.

### Upgrading from 0042 through 0051 and recovering from a failed deployment

1. Stop all writers, including sync workers. Take a consistent backup and test restoring it to an isolated database. On the restored copy, record the number of categorized transfer legs with `SELECT count(*) FROM transactions WHERE transfer_id IS NOT NULL AND category_id IS NOT NULL`. Check `SELECT version_num FROM alembic_version`, compare ledger counts and account balances, and smoke-test the matching application there with sync disabled.
2. Upgrade the live database with writes still paused. Verify revision `0052`, repeat the count from step 1 on the live database and confirm it is zero, even if the backup already had no categorized transfer legs. Compare balances and verify that the saved `out_category_id` and `in_category_id` values in `transfers` match the backup. Verify that the matching web bundle can load and recalculate a budget against the updated API before reopening access and writes. Accounts upgraded from 0042 start on budget; existing 0043–0047 flags are preserved.
3. If the bundle fails to deploy or a stale client reports `invalid_basis`, keep access paused. Refresh cached assets and retest with the matching web bundle. If startup or budget recalculation still fails **before writes resume**, restore the verified backup and restart the matching API and web bundle. Restarting the old image alone is insufficient on either backend. SQLite refuses a downgrade to 0045 while any transfer crosses the budget boundary. Downgrading cannot recover cleared transfer categories. [Back up receipt decisions before downgrading to 0043](importing.md#sqlite-rollback-across-revision-0044). Downgrade to 0042 only while no account is off budget.
4. **After accepting writes**, stop writers and preserve the current database. Roll forward with a compatible 0052 build. Do not drop the flag, edit the revision marker, or overwrite later transactions with the old backup. If recovery requires a restore, reconcile all later writes and off-budget balances separately before reopening access.

### Earlier revisions

Back up dashboard layouts before rollback. SQLite refuses to downgrade to 0040 while any rows remain. Archive and verify them before removal, then restore them after re-upgrading and before starting the API so stale browser layouts cannot be imported instead.

## Rehearse revisions 0036 through 0052

With local PostgreSQL binaries and the project toolchain installed, run:

```sh
export PATH="$(pg_config --bindir):$PATH"
bash scripts/pgtests/run.sh -k 'test_refund_upgrade or test_financial_create or test_financial_writes or test_refund_part or test_mcp_split'
```

The tests use a disposable Unix-socket cluster, not a configured database. They import a populated ledger at each revision from 0036 through 0052 and apply any pending migrations. The 0036 path links a later credit through the application. Later sources already contain that link, and sources from 0038 onward also include the transaction currency and masked card suffix. Upgrades to 0046 must clear the live category on a legacy transfer without changing its saved pre-link category. Sources from 0047 include both a default-source quote and a manual quote, plus a non-default reporting currency. Sources from 0048 preserve a custom time zone. Sources from 0049 onward also check exact copy of NULL, zero and signed 64-bit transaction amounts. A 0052 copy preserves skipped onboarding progress alongside keyed financial receipts. Upgrades from 0048 test the revision guard and transactional rollback. All paths must keep the original whole-purchase link and distinguish two equal allocations by UID. Both January budget activity and economic spending total 8.00: 7.00 for Food and 1.00 for Books. The February credit reduces only the targeted Books allocation.

Back up the ledger before migration. SQLite downgrade to 0036 refuses to discard part links. For PostgreSQL, do not drop the column to roll back: restore a consistent pre-upgrade backup before accepting new writes or reconcile later writes separately.

For a sync rollback check, run `bash scripts/pgtests/run.sh -k test_http_retry_after_rollback`.
The [retry tests](../server/tests/integration/test_manual_sync.py) inject a
receipt insertion failure with a database-specific trigger. Local and remote
runner attempts must leave no transaction, import batch or receipt. Retrying
with the same key then imports once and replays the committed response.

The shared [sync fault helper](../server/tests/sync_fault.py) also exercises
failed coverage or progress writes, a skipped journal update, and failure on
the second receipt. The [stream tests](../server/tests/integration/test_sync_stream.py)
require the worker to resume at the first uncommitted window without losing or
duplicating the earlier one. These triggers are test-only, not migrations.

### PostgreSQL Alembic shadow check

`server/postgres/graph` is a comparison, not a second production writer. Keep
SQLite on its existing context. Do not edit historical SQL or stamp the database.
The deployed hook still handles 0021 through 0052, including grants. The shadow
anchor is 0048, not a bootstrap: the old SQL writes `alembic_version` itself,
so Alembic independently expresses the two nullable additions followed by
push storage, financial create receipts and onboarding progress with its runtime
grant. Alembic writes each revision once.
Checksums remain pinned for 0048:0049, 0048:0050 and 0048:0051 alongside 0048:0052.
The private comparison checks columns, indexes, constraints and ledger rows
against the numbered 0052 path from 0048, 0049, 0050 and 0051, then verifies
a repeated run and refusal on column, constraint or onboarding grant drift.
`version_num` remains `VARCHAR(32)` with zero-padded identifiers.

```sh
uv run --locked --group test python -m monori.server.postgres.graph
bash scripts/pgtests/contract.sh
bash scripts/pgtests/run.sh -k test_refund_upgrade
```

The first command prints SQL only. The second verifies frozen history and the
exact reviewed offline SQL and runs checksum-pinned Squawk. The last compares
online catalogs and transaction rows against the historical path on a private
cluster. Two contenders must produce one application and one no-op. The test
compares parsed online DDL to the offline plan, denies the runtime role, injects
failures on the second column and onboarding grant, then reconnects to verify the committed result.
Use the [two-backend rehearsal](release-environments.md#staged-promotion-runbook-not-activated)
separately. Never run these tests against user data.

The frozen range is deliberately REVIEW, even for this Expand. A mismatch,
missing tool or new head stops CI. For a successor, propose one reviewed linear
Alembic revision, its offline range and online equivalence tests; do not extend
this shadow snapshot by merely refreshing hashes. Before adopting a new head,
move bootstrap and restore consumers to the same graph and prove immutable-image
rehearsal, sync handoff, catalog checks and protected evidence. Only then retire
`schema_upgrade.py` and the pair gate together with their last consumers.
Backfills need resumable bounded batches; Contract needs proof that old readers
and writers are gone and the rollback window has closed. Reverting the shadow
check changes no database state. After expansion revert the application only.
