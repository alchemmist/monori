# Accounts & transfers

An **account** is where money physically sits — a bank card, cash in your pocket,
a savings account. Every transaction belongs to exactly one account, so monori
can track each balance separately and tell your app's picture apart from any one
bank's.

New registrations start with Cash. For older databases, distinguish the
[accounts migration](data-model.md#accounts-migration) from
[assigning unowned records](configuration.md#existing-installations-and-unowned-data).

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
  and mixed currencies prevent Budget and analytics projections,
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

If recurring payments are enabled, deleting an account also deletes its
schedules and reminder history. Reassigning transactions does not move schedules.

### Balances

For reconciliation start with the opening balance. Adjustments count even
when hidden. Other rows must be visible and categorized, split, linked as a
transfer or marked with transfer source. Ordinary uncategorized payments
do not count. A tracking balance is still real even when excluded from Budget.

### Internal valuation checks

The public API still uses the [legacy currency contract](api.md#currency-compatibility).
Only trusted internal writes can request valuation. They check a new or edited
opening in the owner's reporting currency before commit. The opening date wins;
only a missing date follows the earliest transaction (even hidden), then today
in UTC if the account is empty. A blank date is invalid. Zero and same-currency
amounts need no quote, but still require valid dates and currencies.

For example, moving a January transaction into an account whose first transaction
was in March can move its undated opening back to January. A March quote cannot
price that opening. The internal move check runs **after** the move, under the
same write lock, for both surviving accounts. When deleting and reassigning,
only the destination survives. Reassignment checks the moved rows in both
account and reporting units, preserves their original currencies and refuses
to carry an explicit bank posting, even zero, to a different account.

Internal reconciliation refuses mixed or unconfirmed currencies and explicit
postings: the current balance calculation uses raw movements. Otherwise an
adjustment uses the account currency and its own dated reporting value. A
missing price or unsafe amount rolls back the write, including any receipt.
These checks do not certify unrelated history or enable multi-currency balances.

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
Equal and opposite legs cancel in the combined balance.

### Transfers monori finds for you

Statement detection looks for opposite equal amounts on different accounts.
Splits, adjustments and linked refunds are excluded. Eligible pairs within a
day can merge automatically, except when one description suggests a transfer
and the other is nonblank without a transfer hint. Review mismatches and looser
matches under **Find transfers**. Dismissing a pair excludes it from detection.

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
