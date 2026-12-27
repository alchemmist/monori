# Household history (offline inputs, version 1)

From the repository root with the server workspace installed:

```sh
python -m monori.server.fixtures
python -m monori.server.fixtures --as-of 2026-06-15 --seed 822 --story
python -m pytest server/fixtures/tests
```

The CLI prints a manifest. `--story` adds **internal** inputs including hidden activity.
Neither writes to PostgreSQL nor changes the demo. Storage, production serializers and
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
