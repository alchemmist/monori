# Household history (version 3)

From the repository root with the server workspace installed:

```sh
python -m monori.server.fixtures
python -m monori.server.fixtures --as-of 2026-06-15 --seed 822 --story
python -m pytest server/fixtures/tests
```

The CLI prints a manifest. `--story` adds **internal** inputs including hidden activity.
Neither command writes to PostgreSQL or changes the demo. For the staged browser rollout see in [#822](https://github.com/alchemmist/monori/issues/822).

Sasha closes a campus card, earns a North Studio salary, pays rent and saves for a house.
Use signed RUB kopecks and Gregorian dates (browser-local at reference noon, no UTC or system clock).
Include 35 prior months and the current month through the selected day. Monthly plans repeat; `None` means empty.
Sort by day then key. Index all entries before linking: incoming legs can sort first on the same day.

| State                  | Lookup                                    | Expected outcome at the default date                 |
| ---------------------- | ----------------------------------------- | ---------------------------------------------------- |
| Payroll and rent       | `salary.2026-06`, `rent.2026-06`          | +145,000 and −65,000 RUB                             |
| Overspend              | `coffee`                                  | eight 235 RUB purchases against 500 RUB              |
| Cash and deposit       | `cash.in.2026-06`, `save.in.2026-06`      | balanced pairs, only deposit crosses budget boundary |
| Archive                | `account.old`                             | closing dinner consumes entire opening balance       |
| Split                  | `purchase.picnic`                         | books and food sum to −100,001 kopecks               |
| Returns                | `purchase.coat`, `purchase.atlas`         | 7,000 RUB retained cost and full refund respectively |
| No plan / unused       | `books`, `visa`                           | book purchases without plan; no visa activity        |
| Hidden / uncategorized | `hidden.verification`, `purchase.pending` | one kopeck hidden; searchable flower comment         |

Last complete month milestones include both refunds even on day one. Grocery variation is seeded by date.
Fingerprint all inputs as compact sorted-key UTF-8 JSON. Never refresh the golden digest automatically.
Compare `--story` outputs, review amounts and links, update assertions and bump the version for published changes.
Test materialized tenant ownership, projections and financial calculations separately.

## Goals, rule priority and reports

Version 2 adds 43 goal assignments to the original 216 budget cells. It does not
create new bank movements for money already transferred. On 15 June 2026:

| Scenario           | Inputs                                                                            | Observable result                                                                                                                          |
| ------------------ | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `goal.home`        | 36 monthly deposits of 35,000 RUB                                                 | 1,260,000 of 2,520,000 RUB (50%), active; deadline June 2029                                                                               |
| `goal.bike`        | February–May 2026, 800 RUB/month                                                  | 3,200 RUB set aside for the outstanding bike balance; achieved, not repaid                                                                 |
| `goal.campus`      | July–September 2023, 1,500 RUB/month                                              | Archived with all 4,500 RUB of historical assignments retained                                                                             |
| `purchase.pending` | Flower purchase matches `rule.flowers` then `rule.corner`; `rule.journals` paused | One pending conflict; preview picks Gifts, not Groceries. Only explicit confirmation changes the transaction; the flower comment survives. |
| Monthly dashboard  | Five account cards, eight metrics, six charts                                     | Saved amount first among metrics, income beside spending                                                                                   |
| Annual analytics   | Seven metrics and fourteen charts                                                 | Full-width report below the metrics; report and monthly coordinates are independent                                                        |

`dashboard.py` stores a personalized layout, not a copy of the frontend's default placement.
The persisted widget identifiers follow `web/src/pages/DashboardLayout.tsx` and its two card
providers. Only account cards need tenant-specific IDs. Update the inventory and the independent
count/geometry assertions when adding a widget. The input digest covers placements, goals,
schedules, merchant conditions and their priority, not the database-generated IDs.

The 0047 migration adds a reporting currency and global exchange rates. This household is
RUB-only, so keep the RUB default and leave the shared rates untouched. Leave both
0049 transaction amounts (`base_amount`, `actual_account_amount`) NULL. A version 1 or 2 copy
is not migrated in place: use a different name or a fresh disposable cluster.

## Statement and receipt provenance

Version 3 has 961 ledger entries (960 visible). `provenance.statement` is the
single source for the paste sample used by `server/tests/conftest.py`. The
legacy tests still use January 2026. The household uses the fifth and sixth of
the last **complete** month, including when `as_of` is January 1. The input
digest includes the synthetic statement text, normalized receipts and ledger
facts. The internal `--story` output is not a public export.

| Scenario          | Expected behavior                                                                                                                                                                           |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `statement.lenta` | 100 RUB by card at 10:00. Receipt `0:1:0` totals 125 RUB including 25 RUB cash; only the 100 RUB electronic component matches.                                                              |
| `statement.okey`  | 200 RUB by card at 11:00. `0:2:0` and `0:3:0` compete for this single debit. Neither wins automatically.                                                                                    |
| `0:4:0`           | 72.50 RUB entirely in cash, no automatic match and no extra ledger debit.                                                                                                                   |
| Paste replay      | After editing the first description, pasting both original rows again inserts zero and skips two. A second occurrence in the same paste is new; another account has independent identities. |

Use the production paste parser and `commit_rows` for the two purchases, not
manual rows with a forged source. A statement paste does not create workbook
or connected-sync batches: `batch_id` stays null. Keep the original timestamps
and account-scoped `import_hash` distinct from editable current values.
The May 2026 food outflow is 19,259.48 RUB: four market purchases, 400 RUB of
the split picnic and 300 RUB from the statement. Receipt evidence adds no outflow.

The `0:*:0` keys and sellers are synthetic, with no buyer or taxpayer identity.
Use `receipt_from_fiscal` and `match_receipts` locally after loading all ledger
rows. No FNS session, phone, real fiscal data or live bank is needed. The
PostgreSQL suite checks cross-user denial, stale receipt decisions, preserved
manual choices on replay, and atomic rollback when receipt persistence fails.

## Live demo accounts

`/demo` opens a scoped bearer session through [the API](../app/demo.py). It uses the
regular account, budget, dashboard, ledger and paging handlers. The client stores
only the demo bearer in session storage, never replaces a personal login, and uses
the story reference day for the initial report period. No offline fallback.

The API materializes the full story into a temporary SQLite database with the
normal schema, even on PostgreSQL deployments. Public sessions share this read-only
account. Writable stages create a separate account and database per session with distinct
user IDs for cache isolation. Both modes include hidden activity,
rules, layout and synthetic receipts. Writes survive reload but not a worker restart
or the two-hour lifetime. The single-worker registry admits 64 writable sessions;
expired copies are reclaimed on the next handshake. Use synthetic data only. There
is no shared password, personal database access, connector, MCP or admin authority.
This does not replace the PostgreSQL household suite or the reviewer account.

**Add demo data** is a separate, authenticated [atomic append](append.py) to the
current user's real database. It reuses the same generators and financial writers,
including hidden rows, goals, transfers, splits, refunds and receipt links. Dedicated
`Demo ·` groups and unique account names preserve existing data. The operation never
replaces the user's rules, layout or default account and never matches receipts
against their own purchases. A completed fingerprint is a no-op; conflicting group
names, receipts or partial/older imports fail without committing partial data.

## Static demo export

```sh
bash scripts/pgtests/run.sh --export-demo --as-of 2026-06-15 --seed 822 > /tmp/monori-demo.json
```

This produces `{version, asOf, fingerprint, snapshot}` in canonical UTF-8 JSON.
Only `snapshot` contains financial data. It uses the wire format of `/api/snapshot`
(including snake-case transfer fields); use the normal snapshot decoder. The
fingerprint identifies the source story, not the file bytes. Choose a civil
reference date explicitly for a refreshed release. The default stays pinned for
reproducibility. After reviewing the diff, copy the output to `web/src/demo/household.json`.
The normal PostgreSQL harness compares this file byte for byte with the fresh export.
This export is a test oracle only. Neither `/demo` nor Settings imports the file.

Unlike `--story`, this path never accepts a stored ledger, account name, DSN or
input JSON. It verifies private cluster ownership and refuses a non-empty schema
before applying numbered migrations and generating a fresh user in a single
transaction. It checks deferred constraints, serializes the visible snapshot
and rolls back, even on success. No persistent demo identity is created.

Public output excludes hidden activity, auth and receipt data, card suffixes,
connection details and internal lookup keys. New DTO fields require explicit
review. Disconnected accounts keep the API's empty connection fields. The
export replaces random transfer and split identifiers consistently and orders
same-day transfers by outgoing leg. The harness compares two exports byte for
byte and compares every normalized field with a separately provisioned login.

## Disposable PostgreSQL

Run `bash scripts/pgtests/run.sh --fixtures-only` from the repository root with
`uv` and PostgreSQL server/client binaries on `PATH`. This starts a private
Unix-socket cluster, applies the real migrations via the existing PostgreSQL
test plugin, runs the fixture checks and removes that cluster on exit. The
normal `scripts/pgtests/run.sh` runs them before the existing finance selection;
its `-k` filter applies only to the latter. No Docker or external database is used.

Inside that trusted harness, after migration, orchestration can call:

```sh
MONORI_FIXTURE_TARGET=private-pgtests uv run --locked --group test \
  python -m monori.server.fixtures.postgres --name reviewer --as-of 2026-06-15
```

The caller must supply a private `MONORI_FIXTURE_PASSWORD` through the process
environment (never a command argument or public asset). The command creates
`reviewer@example.invalid`, not an admin or SSO identity. It prints only creation
status and the **input** manifest. A DSN is not a target selector: the harness
provides `MONORI_TEST_CLUSTER`, a private directory with a socket and the cluster
system identifier recorded at creation. The writer checks those, the server's
actual data directory, disabled TCP listening, database name, ownership and
schema revision before writing. Do not copy this marker to another server.
Remote targets including Kosm are intentionally not supported by this adapter.

Only schema revision `0052` is accepted. `onboarding_progress` stays empty:
the household is not a personal first-run session. When adding a migration, review the
fixture mapping and update the exact revision in `postgres._verify_schema` alongside
`server/postgres/revision`. Do not accept unknown future schemas by range.
The seed explicitly uses `READ COMMITTED` so a concurrent initializer sees the
committed copy after waiting for the transaction-scoped application write lock.

The seed uses Argon2 hashing, transaction dedup
hashes, transfer service, revision triggers and snapshot serializer. Account,
category and transaction IDs in `fixture_copies.lookup` are private creation-time
references scoped to the copy, not identifiers for public clients. IDs, generated
UUIDs, transfer IDs and salted hashes are not story facts. No bank connections,
sync jobs or external notifications are created.

- Same name, credentials and fingerprint: reuse without replaying writes, even
  after manual edits. The fingerprint describes the original input, not current
  ledger contents; a deleted purchase is not restored.
- Different version, inputs or credentials: refuse. Use a fresh name or start a
  new disposable cluster; there is no reset or takeover operation.
- An unmarked colliding identity is never adopted. A legacy `preview_seed_v1`
  and its disabled account remain untouched; the new copy is a separate tenant.

The PostgreSQL tests sign in through `/api/auth/token`, read `/api/snapshot`,
check the native budget frame and persist a budget change. The two-year frame
ends in December 2026, even though its basis starts in 2023. June coffee spending
is 15 × 235 RUB in 2025 and 8 × 235 RUB in 2026. June 2026 income is salary alone;
neither the ATM nor deposit legs add income. Failure tests check rollback after
a late split constraint violation, concurrent startup, tenant separation, target
refusal and restart behavior.

## Trusted PR beta

The preview images, not the production server, opt in to `kosm-pr`. Startup
accepts only a PR pod and a Kosm PostgreSQL binding with verified TLS, the
platform host and CA, and the same generated name for the database and its
unprivileged owner. After connection it checks the actual login, owner and
privileges before running any migration. The separate `internal-smoke` mode
is restricted to the CI hostname, `db` service and `kosm_test` owner. The
release rehearsal uses its original private Unix socket, never a preview login.

The API starts after schema migration, the private fixture marker and all
business rows commit together. `reviewer@example.invalid` is not an admin.
Connection creation is blocked for that user in the API and in PostgreSQL.
The earlier disabled `preview@example.invalid` and any manually registered users
remain separate. Startup never resets an existing reviewer, including after a
manual edit. A conflicting identity, changed fingerprint or rotated binding
secret fails closed. Provision a new isolated preview instead of deleting rows.

A preview created before the onboarding revision moved to 0052 may already
have `onboarding_progress` at 0050 instead of the push tables. The numbered
migration refuses to replace that table and startup rolls back. Preserve the
reviewer database and request an isolated preview; never restamp or reset it.

Only the preview upgrader recognizes the earlier recurring `0047` from `a6bf587d`.
It checks the schema before applying the missing exchange-rate migration and
upgrading the schedules in place. Pending reminders had no historical snapshots:
the upgrade captures the current schedule with the original due date, so earlier
edits cannot be reconstructed.

The preview at `dc449044` already reported `0049` but reserved a nonnegative
`actual_account_debit`. Before later migrations, preview startup checks the
trailing amount columns and constraints under the transaction lock. For that
exact shape, and only if every debit is NULL, it removes the old check and
renames the column to `actual_account_amount`. It preserves `base_amount`,
reviewer edits and the fixture marker. An ambiguous shape or a stored debit
(even zero) stops startup; do not reset the preview or infer a sign. This
compatibility step is not part of the production PostgreSQL migration.

### Reviewer access

Only an authorized operator with exec access to the intended preview should
retrieve the reviewer password. Select the running pod for that PR and verify
its revision first. From a private workstation use a clipboard sink, **not**
a CI step, PR comment, recording or shell with command tracing enabled:

```sh
kubectl --context Socrat -n monori-beta exec "$POD" -- \
  /app/.venv/bin/python -c 'from monori.server.fixtures.preview import binding; import sys; sys.stdout.write(binding()[2])' | pbcopy
```

Sign in through the usual login page. Clear the clipboard after pasting. Share
only the per-binding reviewer login through an approved secret channel, never
the database DSN. The password is domain-separated from the random binding
key, stable across pod replacements and independent between bindings. There
is no public credential endpoint, special auth mode or seed route. Treat the
preview as disposable and untrusted: enter no personal or production data.

The PR image smoke test runs startup twice and verifies normal password login,
non-admin identity, ledger counts, lack of connectors and a versioned marker
with a positive ledger revision. `bash scripts/pgtests/run.sh --fixtures-only`
exercises migration, concurrent initializers, restart, legacy upgrade, connector
refusal and accidental-target rejection without needing cluster credentials.

The preview API uses `MONORI_ENCRYPTION_KEY` if supplied. Otherwise beta startup
uses a separate domain of the same Kosm binding secret for saved connections.
Pod replacements preserve credentials and sessions; rotating the binding or
moving from an old pod-local key requires re-entering credentials once. Never
print the derived key or pass it to the browser worker.

## Schema and row coverage

Run `make fixtures-report` for an inventory or `make fixtures-report REPORT_FLAGS=--json`
for the same policy with per-column meaningful-value counts, exceptions, violations and
the input fingerprint. Both return nonzero on violations. No credentials, ledger samples
or URLs are printed. The pgtests harness also runs this gate before exporting the demo;
`make fixtures-check` exercises the negative PostgreSQL probes before Chromium.

1. Review the **migrated** public schema, including the private marker. Add each table to
   `policy.TABLES` and spell out every column. `?` denotes a nullable database column,
   not a waiver of coverage. Record an explicit row scope and expected count, or justify
   an empty, isolated, runtime or infrastructure table. `shared` counts the global
   group type catalog only. Household counts follow ownership joins, not database totals.
2. A populated column needs a non-null, nonzero, nonempty value. Document a narrow
   exception in `policy.EXCEPTIONS` only if the column must stay empty/default. Both a
   stale exception and an unexpected populated value fail. These generic checks do not
   infer business intent or all custom defaults: add scenario assertions for semantics.
3. Review PostgreSQL CHECK definitions in `policy.py`, primary, foreign and unique
   constraints in `keys.py` and enum decisions in `catalog.py`. A new PostgreSQL enum is
   refused until its label coverage is modeled. `pg_get_constraintdef` is a PostgreSQL
   rendering; review differences when upgrading the engine, never refresh blindly.
4. Add a negative case in `tests/postgres_catalog.py` when adding a new policy class.
   Never exempt a whole table from column inventory, including empty connector tables.

### Disposable developer session

Run `make fixtures-seed` interactively with the same dependencies as
`make t-household`. It builds the client and starts a loopback API backed by a
new private PostgreSQL cluster. Open the printed URL. In a private editor,
read `email` and `password` from the indicated mode-0600 file and sign in
normally. Never paste the file into a ticket or log. The fingerprint identifies
the default story before edits. Press Enter in the original terminal to stop
and discard the session. For an independent second household, run the command
again in another terminal and use a separate browser profile. This command
never targets an existing developer database or a hosted deployment.

### Worked field change: searchable transaction comments

Use `transactions.comment` as a running example when adding a business field:

1. After migrating, run `make fixtures-report`. Review the column type and
   nullability, then add its name to the transaction policy in `policy.py`.
   An empty default does not demonstrate search. In `story.py`, the `Entry`
   for `purchase.pending` carries `For Mum 🌷`; `postgres.py` stores that
   comment on the purchase rather than including it in the merchant name.
2. Test the behavior, not just row counts. `tests/postgres_scenarios.py`
   checks that applying a rule preserves the comment in the authenticated
   snapshot. `tests/postgres_catalog.py` removes comments from the target
   household while a second household stays populated: coverage must fail.
   Check the public DTO allowlist in `export.py` separately. Only synthetic,
   public-safe fields belong there.
3. For a new handle, publish its ID in `browser.py` and require that key in
   `web/e2e/fixtures/household.ts`. In `web/e2e/ledger.household.ts`, the
   browser searches for `🌷` and compares the sole matching row against
   `household.ids["purchase.pending"]`, not a database sequence number.
4. Review the story version, fingerprint and public artifact diff. For money
   changes, calculate the expected deltas in minor units from the affected
   entries first. Check them against the native packet assertions in
   `tests/postgres.py` and the displayed values after rounding. Do not copy
   program output into the expectations. Run `make fixtures-check`.

For a historical regression, follow `historical.py`: name the state, restrict
it to the private cluster and the intended owner, and mutate a fresh copy
only. Add the positive and negative packet assertions to `tests/postgres_history.py`
and the named browser case to `web/e2e/visibility.household.ts`. Keep those
mutations out of `generate()`, the public artifact and reviewer provisioning.

## Delivery matrix and visual review (#822)

Compare the [pre-migration inventory](https://github.com/alchemmist/monori/issues/822#issuecomment-8118409619)
with the reference household below. Paths in the browser column are relative to `web/e2e/`.

| Capability                    | Materialized evidence                                              | Consumer and expected result                                                                                                                                         |
| ----------------------------- | ------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Identity and isolation        | `users`, `fixture_copies`, `accounts`                              | Real token login; separate writer, retry and reviewer copies. The campus account closes at zero and the bike balance is negative.                                    |
| History and search            | `transactions`, import provenance                                  | `ledger.household.ts`, `history.household.ts`: 960 visible rows, Unicode search selects the pending purchase, pagination survives reload.                            |
| Plans and reporting           | `budgets`, `categories`, `dashboard_layouts`                       | `ledger.household.ts`: 80,817 RUB spent, 1,260,000 RUB on deposit and −1,880 RUB coffee activity before and after reload.                                            |
| Transfers, splits and refunds | `transfers`, `splits`, `refund_links`                              | `history.household.ts`, `visibility.household.ts`: both picnic parts persist; only fully visible transfers reach MFK. Four historical cases require private storage. |
| Goals and rules               | Goal categories, assignments, `transaction_rules`                  | `postgres_scenarios.py` and focused goal/rule journeys: three lifecycle states, ordered merchant conflict, explicit application.                                     |
| Imports and offline data      | Imported transactions, `fns_receipts`, workbook and sync isolation | `statement-import.household.ts`, `workbook.household.ts`, `sync-browser.spec.ts`: duplicate detection, independent destination, isolated synthetic connector only.   |
| Recurring activity            | Posted monthly entries, no future scheduler jobs                   | `postgres_catalog.py` checks empty schedule tables. The reference household must not create new payments or reminders as wall time advances.                         |

Production client, private PostgreSQL, normal authenticated session, 15 June 2026:
[dashboard](screens/dashboard.png) and [budget scrolled to June](screens/budget.png).
These are review evidence, not automatically refreshed pixel expectations. The negative
available amount is visible; it is not the deposit balance. Reproduce with `make fixtures-seed`
and set the browser clock to the reference noon before opening the app.
