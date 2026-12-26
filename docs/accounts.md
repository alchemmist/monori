# Accounts & transfers

An **account** is where money physically sits — a bank card, cash in your pocket,
a savings account. Every transaction belongs to exactly one account, so monori
can track each balance separately and tell your app's picture apart from any one
bank's.

If you are upgrading from an earlier version, there is nothing to do: a default
**T-Bank** account is created automatically and all your existing transactions
are moved onto it, so everything behaves exactly as before.

For connected accounts, see [Choosing what to sync](sync-history.md) before
linking multiple accounts or rechecking a statement.

## Managing accounts

Accounts live on the **Accounts** page in the sidebar. Each one has:

- a **name** (unique),
- a **type** — `card`, `cash`, `savings`, or `other`,
- an independent **Exclude from budget** checkbox,
- an **icon and color** — a glyph from a small set plus a color; the glyph and
  its tile take the color (a saturated glyph over a translucent tint). Or **upload
  a custom image** (e.g. a bank logo), which replaces the glyph and color
  entirely. An image you've already added to one account can be reused on another
  straight from the picker. Uploaded images are downscaled and stored inline with
  the account,
- a **currency** — what money on this account is held in. New transactions here
  are recorded in it, and the account's balance is shown in it; totals across
  accounts are converted into your reporting currency (see
  [Currencies](currencies.md)),
- an **opening balance** — what the account held before the first recorded
  transaction. For budget accounts, it also counts as money to hand out on the
  [Budget](budgeting.md) page. Tracking balances are excluded,
- an **opening date** — when that balance was on the account, which decides the
  month it lands in on the Budget page. New accounts default to today; left
  empty, the balance follows the account's earliest transaction. Reporting
  conversion uses that same date; if neither a date nor a transaction exists,
  it uses today's rate until a historical date is available.

From the list you can create, rename, reorder, **archive** (hide without
deleting), and delete accounts. Deleting an account asks where its transactions
should go: they are reassigned to another account, never lost. Because every
transaction must belong to an account, you cannot delete a non-empty account
without choosing a target, and you cannot delete the last remaining account.

### Balances

An account's **running balance** is its opening balance plus its categorized
transactions, its transfer legs and its reconcile adjustments. An uncategorized
row that is not part of a transfer is money the ledger has not accepted yet:
the budget ignores it, and so does the balance — assigning or clearing a
category moves both views together, never one without the other. Balances show
as cards on the [Dashboard](dashboard-analytics.md), and the dashboard's
account filter narrows every chart to a single account.

## Tracking accounts

Check **Exclude from budget** to track a balance without including it in
**Available to budget**. Any account type can be on or off budget. For example,
keep everyday cash on budget and a cash reserve off budget. The accounts list
shows **On budget** or **Off budget** next to each type. New and existing
accounts are on budget by default.

Tracking opening balances, income, expenses, refunds and reconciliation adjustments
stay outside the envelope budget and budget income/expense analytics. Account
balances still include them, so tracking assets remain visible alongside your other
balances. A dedicated net-worth history chart remains tracked in issue #19.

Transfers across the budget boundary need a category on the budget side:

| Direction | Budget effect |
| --- | --- |
| Budget → tracking | Expense from the selected expense or goal category |
| Tracking → budget | Income added to Available to budget |
| Tracking → tracking | None; no category |

A transfer preserves total account balances. For example, moving 500 from a
budget account to a tracking account spends 500 from the selected savings category
and adds 500 to the tracking balance; it does not destroy 500 of your assets.

Budget participation cannot change once an account has transactions. Create a new
account and transfer money instead. Account deletion cannot reassign transactions
across the budget boundary. Categories used by budget transfers can be merged into
another category of the same kind, but cannot be deleted or cleared. Refund links
must stay on the same side of the boundary; use a transfer for cross-boundary moves.

## Transfers

Moving money between two of your own **budget** accounts is a **transfer**, not spending.
Use the **Transfer** button on the Transactions page: pick the source and
destination accounts, an amount, and a date.

A transfer links two transactions: money out of the source and money into the
destination. Keeping both rows lets a re-sync recognize the bank entries instead
of importing them again. For different currencies, enter both the amount sent
and the amount received. Bank spreads and rounding can change the combined
reporting value.

Both legs are uncategorized when the accounts have the same budget participation.
Transfers across the budget boundary retain a category on the budget side, as
described above.

### Transfers monori finds for you

Most transfers are never created by hand: the bank delivers both legs and monori
pairs them up. After every import and every sync it looks for an outflow and an
inflow of exactly the same amount in the same currency on two different accounts. A pair a day or
less apart is merged straight away; a looser match is offered under **Find
transfers** on the Transactions page, where it can be confirmed or dismissed —
and a dismissed pair is never offered again. Across the budget boundary, a matching
category must already be assigned to the budget-side transaction before linking;
automatic detection does not guess that category.

A transfer with a fee (1000 out, 995 in) is never matched automatically, because
guessing which difference is a fee and which is a coincidence is not something
worth being wrong about. Merge those yourself from **Find transfers**.

### Splitting one apart

Select the transfer and click **Unmerge** in the dock to undo the merge:
both transactions stay in the ledger and get back whatever categories they
carried before. Removing the money as well is **Delete both transactions**,
which is deliberately a separate action.

## Reconcile

**Reconcile** checks monori against reality. Open it from an account's menu on
the Accounts page, enter the account's **actual bank balance**, and monori posts a single
`adjustment` transaction for the difference so the computed balance matches your
bank. If the two already agree, nothing is posted.

A transaction may retain a different currency after an explicit override or an
account move. Both the displayed balance and reconciliation convert that row
into the account currency using its transaction date; they never sum the raw
foreign amount as if it were local money.

## Budgets stay global

Envelopes and the budget math span all **on-budget** accounts together — a budget is about *what* the money is for (its category and month),
not *where* it sits. Accounts answer "how much is in each place"; budgets answer
"how much is allotted to each purpose".
