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
- a **currency** — choose it when creating the account. It is read-only after
  creation, even before the first transaction. Monori does not convert balances
  (full multi-currency is tracked in issue #29),
- an **opening balance** — what the account held before the first recorded
  transaction. For budget accounts, it also counts as money to hand out on the
  [Budget](budgeting.md) page. Tracking balances are excluded,
- an **opening date** — when that balance was on the account, which decides the
  month it lands in on the Budget page. New accounts default to today; left
  empty, the balance follows the account's earliest transaction.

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

Transfers never count as income or expenses. Moving 500 from a budget account
into a tracking account reduces **Available to budget** by 500. Moving it back
adds 500. The change applies on the date of the budget account's transaction.
Transfers between two budget accounts or two tracking accounts have no budget effect.

You can change **Exclude from budget** even after recording transactions. The
budget and reports update for the account's entire history. Account balances
and transfer links stay intact. A refund and its purchase must stay on the same
side of the budget boundary. If a change would separate them, Monori rejects
it. To remove the link, select the refund on the Transactions page, choose
**Unlink refund**, then retry the account change. Account deletion cannot reassign transactions
across that boundary.

## Transfers

Moving money between two of your own accounts is a **transfer**, not spending.
Use the **Transfer** button on the Transactions page: pick the source and
destination accounts, an amount, and a date.

Under the hood a transfer is two rows — money out of the source, the same amount
into the destination — merged into one transfer entity. **Both rows stay real
transactions**, which is the point: the bank sends them itself, and keeping them
means a re-sync recognizes them instead of importing them again. Both legs are
uncategorized, regardless of which accounts participate in the budget.
Total account balances are unchanged, since the two legs cancel out.

### Transfers monori finds for you

Most transfers are never created by hand: the bank delivers both legs and monori
pairs them up. After every import and every sync it looks for an outflow and an
inflow of exactly the same amount on two different accounts. A pair a day or
less apart is merged straight away; a looser match is offered under **Find
transfers** on the Transactions page, where it can be confirmed or dismissed —
and a dismissed pair is never offered again.

A transfer with a fee (1000 out, 995 in) is never matched automatically, because
guessing which difference is a fee and which is a coincidence is not something
worth being wrong about. Merge those yourself from **Find transfers**.

### Splitting one apart

Select the transfer and click **Unmerge** in the dock to undo the merge:
both transactions stay in the ledger and recover their original categories
if those categories still exist. Deleting a category also removes it from the
saved classification, so that leg returns uncategorized. Automatic detection
will not merge the same pair again. Removing the money as well is **Delete both transactions**,
which is deliberately a separate action.

## Reconcile

**Reconcile** checks monori against reality. Open it from an account's menu on
the Accounts page, enter the account's **actual bank balance**, and monori posts a single
`adjustment` transaction for the difference so the computed balance matches your
bank. If the two already agree, nothing is posted.

## Budgets stay global

Envelopes and the budget math span all **on-budget** accounts together — a budget is about *what* the money is for (its category and month),
not *where* it sits. Accounts answer "how much is in each place"; budgets answer
"how much is allotted to each purpose".
