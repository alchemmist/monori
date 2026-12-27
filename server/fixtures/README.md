# Household history (version 2)

From the repository root with the server workspace installed:

```sh
python -m monori.server.fixtures
python -m monori.server.fixtures --as-of 2026-06-15 --seed 822 --story
python -m pytest server/fixtures/tests
```

The CLI prints a manifest. `--story` adds **internal** inputs including hidden activity.
Neither command writes to PostgreSQL or changes the demo. Public export and
browser integration follow in [#822](https://github.com/alchemmist/monori/issues/822).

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
RUB-only, so keep the RUB default and leave the shared rates untouched. A version 1 copy
is not migrated in place: use a different name or a fresh disposable cluster.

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

Only schema revision `0047` is accepted. When adding a migration, review the
fixture mapping and update the exact revision in `postgres._verify` alongside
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
