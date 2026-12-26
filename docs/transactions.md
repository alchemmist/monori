# Transactions

Transactions are the ledger monori budgets against. Each one is a signed amount
(negative is money out, positive is money in), a date, a description, and — once
categorized — a link to a category. A transaction lands in a budget month by its
date and in an envelope by its category.

Every stored amount is an integer in the transaction's currency. The ledger
shows that original currency; budgets and reports use its `baseAmount`,
converted at the transaction date and rounded to minor units. Moving a row to
another account preserves its original currency. See [Currencies](currencies.md).

## The Transactions page

The **Transactions** page lists the ledger newest-first. It
shows the date (`dd.mm.yyyy`), the description, the bank's own category label, the
signed amount, the account, the assigned category, and your own comment.

### Filters

- **Search** — matches the description, the bank category or your comment,
  case-insensitive.
- **Category** and **Account** — check one or more options in each menu. A row
  must match at least one choice in each active filter. **Uncategorized** can
  be combined with named categories. **All categories** and **All accounts**
  reset their respective filters.
- **Hide** — checked items are excluded. Both **Transfers** and **Hidden** are
  checked by default. Counts reflect the other filters and count a transfer once.
  Changing this filter only affects the view, not budget totals.
- **Date range** — replaces the year selector. Open the calendar and select the
  first and last day, or type
  both dates, then choose **Apply dates**. Both endpoints are included; selecting
  the same day twice filters to that day. Use the calendar heading to jump to a
  month or year. For a full year, choose January 1 through December 31. With no
  applied period, the calendar opens at the latest transaction month, or the
  current month if the ledger is empty. **Reset dates** restores all dates.
- **Amount** — choose **Exact** to enter a signed amount once. In **Range**,
  type signed minimum and maximum amounts in rubles, including
  kopecks with a comma or decimal point, or adjust the slider. Leave either field
  empty for no limit on that side. Both endpoints are included. **Positive** sets
  the range from zero to the largest available amount; **Negative** sets the
  range from the smallest available amount to zero. Both presets include zero
  and update the fields and handles together. **All** clears both bounds. Moving
  a handle or editing a field replaces the preset without a separate sign filter.
  The slider uses range-aware keyboard increments; the fields remain kopeck-exact.
  Hold **Shift** while dragging either handle to resize the range symmetrically
  around its current midpoint. Both handles stop together at a scale limit or
  when they meet.
  Invalid or reversed bounds show an error and keep the last valid filter.
  Closing and reopening the amount panel restores those applied bounds.
  Explicit limits stay applied when other filters change or more transactions load, even if no rows
  match.

Filtering happens live over the loaded snapshot; changing a filter resets you to
the top of the ledger. Bookmark the current URL to restore the search, filters
and sort order. The search text is part of the link.

### SQL filter

Choose **SQL** at the end of the filter bar. Write one SQLite `SELECT` (CTEs work too) and
press **Run SQL** or **Ctrl/⌘ + Enter**. For example, find the ten largest
expenses outside transfers:

```sql
SELECT id FROM transactions
WHERE amount < 0 AND is_transfer = 0 AND is_hidden = 0
ORDER BY amount, id LIMIT 10;
```

The temporary `transactions` table has one row per transaction, not per split.
It includes `id`, `date`, `amount` (signed minor units), `description`, `account`,
`category` (name or NULL), `bank_category`, `comment`, `currency`, `card`, and
0/1 flags `is_transfer`, `is_hidden`, `is_split`. Filter by currency before
comparing amounts across accounts.

For analytics, omit `id`. The tab displays the first 200 result rows without
changing the ledger filter. Text cells are shortened after 256 characters.
For example, get net totals for the entire history, including hidden transactions:

```sql
SELECT currency, SUM(amount) / 100.0 AS total
FROM transactions GROUP BY currency;
```

To filter the ledger, return one `id` column (other columns are fine, including `*`).
The query runs on all your transactions in a browser worker. SQL never goes to
an application database. Duplicate IDs count once. Other filters, including Hide,
still narrow these matches and the table keeps its own sort order. SQL ordering
is useful with `LIMIT`.

Closing the tab keeps the matches. Run again after edits to refresh them.
An error or cancellation keeps the last successful filter; zero matches clears
all rows from view. Use **×** next to SQL to remove only this filter. Reloading
clears both query and matches.

### Loading

The app opens on the newest slice of the ledger and pulls the rest in the
background, so first paint doesn't wait on years of history. While that runs, a
small progress ring sits next to the row count and disappears once the last
chunk lands; older rows and every total that depends on them (budgets, the
dashboard) fill in as they arrive. With **reduce motion** turned on, the ring is
replaced by a plain percentage.

Reloading the page restores your scroll position once the older transactions
have loaded. If you start scrolling while they load, the page follows your
input instead. Returning from another section starts at the top.

### Selecting rows

Click the first column or hold **Command** (Mac) or **Ctrl** (Windows) and
click anywhere in a row. Drag up or down from the first column, or start a
drag anywhere in the row with the same modifier, to select a range. Start on
a checked row to clear a range instead. Drag near the top or bottom of the
window to keep scrolling.

### Categorizing

Each row has an inline category dropdown — pick a category to assign or reassign
the transaction. This is the main day-to-day task after an import: sweep the
uncategorized rows into envelopes so the budget reflects reality. The account
column has a matching dropdown to move a row to a different account.

### Editing a row

Date, description, amount and comment are edited in place: click the value, type
over it, and **Enter** (or **Tab**, or clicking away) saves. **Escape** leaves
the row as it was. The amount is typed in rubles and keeps its sign — a leading
minus is money out, no minus is money in — and is stored as kopecks, so nothing
rounds. Changing the date moves the row to where it belongs in the ledger.

The **Comment** column is yours: the bank never fills it. It is empty and quiet
until you point at a row, and everything typed there is searchable from the
search box above.

Every edit saves in the background and is reflected in the budget, the dashboard
and the balances immediately. If the server refuses the change, the row snaps
back to the value it had and a message says so, rather than leaving a total
quietly wrong until the next reload.

Rows that belong to a transfer, and hidden rows, are read-only: split the
transfer or unhide the row first.

The category picker and its search only offer expense categories for outflows
and income categories for inflows. A linked refund inherits the purchase's
category instead. Removing the link or deleting the purchase clears it.

Schema 0033 leaves existing transactions and splits untouched. Historical
categories remain visible, even when they are no longer available for new
assignments. Changing the amount or category requires a compatible assignment.

### Refunds

Select an incoming transaction and choose **Mark as refund** in the dock to link it to
an original purchase in the same transaction currency. Unlink refunds before
changing either transaction's currency. The dialog shows the refund's date, description and amount
while you choose the purchase. **Change refund link** opens the same dialog for
an existing refund.

For a saved incoming split, choose **Refund part** before selecting the purchase.
Linking moves that part into a separate refund on the same account and date.
The other parts stay on the original transaction. If only one remains, it becomes
a regular categorized inflow. Unlinking does not merge the transactions again.

Purchases with linked refunds show **refunded · amount** below their original
amount. This is the sum of all linked refunds, including partial refunds and
refunds hidden or outside the current filters. Click it to navigate to a linked
refund. Editing a refund or changing, removing or deleting its link updates the
displayed total.

### Hiding and restoring transactions

Select one or more rows in the first column and click the crossed-out eye in
the dock to hide them from totals. To restore them, uncheck **Hidden** in the
**Hide** filter, select the hidden rows and click the open eye. The action is
unavailable when the selection includes transfers or mixes hidden and visible rows.

### Splitting transactions

Select one or more rows and click the scissors in the dock. Each transaction
gets its own split editor. The first in table order opens immediately; click a
collapsed tab to expand another. Select a split transaction and choose **Edit
split** to change its parts.

Hold **Shift** and drag any divider to move them all together. Only the first
and last amounts change. The group stops when either reaches one kopeck.

### Deleting transactions

Select rows, click the trash icon in the dock and review the confirmation.
Deleting is final. To keep transactions out of totals without losing them,
hide them instead. Deleting a transfer removes both of its transactions.

### Adding a transaction by hand

The **Add transaction** button opens a side tab: pick expense or income, type
the amount in rubles (`123.45` or `123,45` — it is stored as kopecks), and add a
description, date, account, category and comment. **Add** records the row
straight into the ledger and the tab stays open, cleared for the next one, so a
whole run of cash spends goes in without reopening anything. Amount, description
and comment reset after each row; the date, account and category stay put,
because a run of entries is usually from the same day, card and envelope. Enter
records the row from any field.

The tab is docked, not modal: the ledger behind it stays readable and clickable,
the tab collapses to a strip, and it survives navigating to another page.

Manual rows are ordinary transactions with `source` set to `manual` — the
budget, the dashboard and the year grid count them exactly like imported ones.

### Transfers

Uncheck **Transfers** in **Hide** to show each transfer as **one row**
reading `source account → destination account` with
the amount untinted — a transfer nets to zero, so neither red nor green would be
telling the truth. The two transactions behind it are still there: the chevron
on the row opens them up underneath. Select one or more transfer rows and
choose **Unmerge** in the dock to restore both transactions in each pair.

The **Transfer** button records one by hand. **Find transfers** scans the ledger
for pairs the bank delivered as two rows and offers to merge them; monori also
does this by itself after every import and sync.

To link two existing rows manually, select an outflow and an inflow using the
checkboxes beside their descriptions and choose **Merge as transfer**. Check
both accounts before confirming. Changing an account moves that row and affects
balances. Splitting later restores categories, not the previous accounts.

**Find transfers** also offers **Review accounts** for an unmatched pair on
one account when both descriptions suggest transfers, the amounts are opposite
and the dates match. It never moves money to another account automatically.
If the rows came from an import, check the card mapping or fallback account
before importing again: duplicate detection depends on the account.

If only one side is present (for example, an imported incoming bank transfer),
select the row and choose **Convert to transfer** in the dock. Select the
opposite account and confirm **Create transfer**. The original amount and date
are preserved; monori creates the matching outflow or inflow on the selected
account and links the pair immediately. Use **Find transfers** instead when
both sides are already recorded, to avoid creating an extra transaction.
If you later import the real opposite leg from the other bank, it may be added
as another transaction because its bank description or timestamp differs from the generated
**Transfer** leg. To remove the duplicate, split the converted transfer, delete
only the generated **Transfer** leg, then use **Find transfers** to link the two
real bank transactions.

Split transactions, balance adjustments, zero amounts and transactions with
linked refunds cannot be converted.

Transfers are uncategorized on purpose, so they never show up as income or
expense in the budget or on the dashboard. See [Accounts](accounts.md).

### Importing

The **Import statement** button opens the import dialog. See
[Importing statements](importing.md) for the format and the two-step
preview → commit flow.

## Where transactions come from

- **Import** — rows created by pasting a bank statement. Their `source` is
  `import`, and they are deduplicated by a content hash so re-importing an
  overlapping statement does not double them.
- **Manual** — rows entered by hand, through the **Add transaction** tab or the
  API, with `source` set to `manual`.

## Editing beyond the page

Bulk categorization, moves and deletion are available in the [REST API](api.md#transactions) and an
advanced search-and-bulk-edit explorer is tracked in issue #17. Until it ships,
a mass change is a call away through the API.

### Private transaction links

Select one or more rows and choose **Copy transaction link** in the dock.
A single link focuses its transaction in the ledger. A group link displays
only the linked rows, without selecting them for bulk actions. Choose **Show
all** beside **Hide** to return to the full ledger. Selections retain their
membership, not a copy of the data: edits appear immediately and deleted rows
become unavailable. A link does not grant another account access. This action
requires a signed-in ledger and is unavailable in the public demo.
