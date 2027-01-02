# Budgeting

monori is an **envelope** budget. Every month you hand out the money you have to
named envelopes (categories); spending draws each envelope down; whatever is left
rolls forward into the same envelope next month. This is the YNAB model, and the
math is identical to the spreadsheet monori grew from.

## The building blocks

- **Groups** — top-level buckets with a `kind` of `income`, `expense` or `goal`.
  Categories in an income group count as money coming in; categories in an
  expense group are envelopes you spend from.
- **Categories** — the envelopes themselves. Each belongs to one group, has an
  order, an optional set of import keywords, and an archived flag.
- **Budgets** — one number per (category, year, month): how much you assigned to
  that envelope that month. A budget of zero is the same as no budget — the cell
  is cleared.
- **Transactions** — signed amounts (negative is an outflow) that land in a
  category and a month by their date.

## How the math works

Every visible linked refund reduces spending on the original purchase or split
part, regardless of posting month or year. The bank ledger still records the
credit on its actual posting date. Unlinked payments do not reduce spending.

```text
funds          = max(previous balance, 0) + assigned
balance        = funds - purchases + all visible linked refunds on those purchases
available      = previous available + previous expense deficits + opening balances
               + income + net transfers across the budget boundary - total assigned
```

Positive balances carry into the same category. Negative expense balances
reduce the next month's available pool once. A refund can reduce that deficit,
but it never enters the pool as a separate credit.

For example, pay 50,000 on January 31 and link a 47,000 reimbursement on
February 1. January spending becomes 3,000. With 3,000 assigned, there is no
shortfall. With 60,000 assigned, 57,000 carries into February in the same
category. Neither case adds a February credit to Available to Budget.

A positive `available` means you still have money to hand out; a negative one
means you have assigned more than you have.

The budget grid includes **opening balances** in the income line, but they
are not earned income in analytics. Without
an opening date the balance falls back to the month of the account's earliest
transaction; with neither (or a date that predates the grid) it contributes to
the very first month of the range, so its money is never lost.

## Using the budget grid

The **Budget** page renders this as a grid of categories (grouped) against
months. A year selector at the top picks which year you are looking at.
In Year view, scroll fully left or right and move the pointer near that edge to reveal an arrow for the adjacent year, if available. Going forward opens January; going back opens the December end of the grid.

Switch between Year and Month. Unused expenses are hidden by default; a
carried balance counts as use. Goals normally show while active. Goal progress
uses assignments, not purchases. Both goal and expense assignments reduce
available funds; only expense deficits reduce the next pool.

Edit a cell and press Enter or leave the field to commit; Escape cancels.
Fill forward extends the selected amount through December. At the end of the
year range check the new-year controls before copying prior assignments.

### Quick budget

In **Month**, open **Quick budget** for the whole month or use the lightning
button beside a group or category's budgeted amount. In **Year**, use a
month header for its column or a budgeted cell for that category. Each
column uses its own month, regardless of the last month viewed in **Month**.
Group and month actions include hidden and collapsed rows, but never income
or archived categories.

Hover over a Month row, Year cell or month header, or tab to the button.
On touch screens the button is visible without hovering. Click the amount
instead to edit it manually. Only actions that would change at least one
assignment are shown. If none apply, there is no button.

Check the replacements, clears and resulting available amount before choosing
an action. It saves immediately, even if available will be negative.

- **Budget like last month** replaces each assignment with the previous month's
  amount. A zero clears the cell. January uses December of the previous year.
- **Average budgeted** and **Average spent** use the previous three calendar
  months, including zeroes. Spending uses net purchases after linked refunds.
  The result rounds to the nearest kopeck. Missing history hides the action.
- **Cover overspending** adds only the shortfall. If you carried 20 ₽, assigned
  50 ₽ and spent 85 ₽, the new assignment is 65 ₽, leaving a zero balance.
- **Set to target** adds the shortfall against cumulative goal assignments
  through the selected month. It leaves future assignments alone. The combined
  month action covers deficits and funds targets, using the larger shortfall
  when both apply to the same category.

Only changed cells are saved. Quick budget buttons stay disabled until the
save finishes. A category edit updates the grid immediately and rolls back if
rejected. A group or month edit updates the grid after one successful request.
If another edit changed a destination cell, reload and review the new amounts
before retrying.

## Managing categories and groups

Use **Categories** to:

- **create** groups and categories,
- **rename** them and change a category's group,
- set a category's **keywords** for auto-categorization (see
  [Importing](importing.md)),
- **archive** a category to hide it from day-to-day use while keeping its history,
- **reorder** groups and categories,
- **delete** a category. The dialog always asks where its transactions should go,
  and the answer decides what kind of delete it is:
    - **into another category** — for when the same thing ended up split over two
    names ("Cafe" and "Coffee"). The transactions move across, the two keyword
    sets are unioned so auto-categorization keeps working, and the monthly
    budgets follow the spending: a month both categories planned is summed, a
    month only the deleted one planned is carried over as it is. Only categories
    of the same kind are offered — income with income, expense with expense —
    because moving history across the line would flip its sign.
    - **leave uncategorized** — for a category that should never have existed. The
    transactions stay, without a category, and the budget history goes with it.

  Either way the dialog spells out what will happen before you confirm, and
  neither can be undone.

A group can only be deleted once it has no categories.
