# Household history (offline inputs, version 1)

From the repository root with the server workspace installed:

```sh
python -m monori.server.fixtures
python -m monori.server.fixtures --as-of 2026-06-15 --seed 822 --story
python -m pytest server/fixtures/tests
```

The first command prints a manifest. The second includes **internal** inputs,
including hidden activity, not a public snapshot. Neither writes to PostgreSQL
or changes the running demo. Storage, production serializers and browser
consumers are subsequent milestones of [#822](https://github.com/alchemmist/monori/issues/822).

Sasha closes a campus card, earns a monthly salary at North Studio, pays rent
and moves money to a house deposit. All amounts are signed RUB kopecks.
Dates are civil Gregorian days (the browser's local day at the reference noon);
no UTC conversion or system clock. Include the current month through the selected
day and 35 preceding months. Plans repeat each month; `None` is an empty cell.
Rows sort by day then key. Resolve links after indexing **all** entries: an
incoming leg can sort before its outgoing counterpart on the same day.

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

Milestones use the last complete month so even a first-of-month run includes
both refunds. Seeded variation is keyed by grocery date, not iteration order.
The fingerprint includes every input field in sorted-key compact UTF-8 JSON.
When changing facts, compare `--story` outputs, review amounts and relationships,
update affected assertions and bump the version for changed published inputs.
Never refresh the golden digest automatically. Input checks are not a substitute
for testing materialized tenant ownership, projections or financial calculations.
