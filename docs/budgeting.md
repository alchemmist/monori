# Budgeting

monori is an **envelope** budget. Every month you hand out the money you have to
named envelopes (categories); spending draws each envelope down; whatever is left
rolls forward into the same envelope next month. This is the YNAB model, and the
math is identical to the spreadsheet monori grew from.

## The building blocks

- **Groups** — top-level buckets with a `kind` of either `income` or `expense`.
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

**View mode** — a Year / Month toggle:

- **Year** shows all twelve months at once. A density control switches between:
    - **Full** — assigned, activity, and running balance for every cell;
    - **Plan** — just what you assigned;
    - **Actual** — activity and balance, for reviewing what happened.
- **Month** zooms into a single month (picked with a month selector) for
  focused editing, with summary cards on top:
    - **To be budgeted** — the `available` pool at the end of the month;
    - **Income** — total income for the month;
    - **Overspent** — the uncovered total this month.

Editing is inline: click a budget cell and type an amount. Changes are applied
optimistically in the UI and saved to the backend immediately, so the balances
and the "to be budgeted" figure recompute as you type.

## Managing categories and groups

From the budget grid you can:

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
