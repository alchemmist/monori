# Importing statements

Instead of typing transactions in by hand, you paste a bank statement export and
monori parses it, auto-categorizes each row from your keywords, drops duplicates,
and lets you review everything before it touches the database.

## The statement format

The importer reads the bank's own statement export — one transaction per line:

- **Delimiter** — tab or semicolon (auto-detected per line; tab wins if present).
- **Dates** — `dd.mm.yyyy`, optionally with a time: `dd.mm.yyyy hh:mm[:ss]`.
- **Amounts** — decimal commas, thousands spaces: `-1 500,00` becomes `-150000`
  kopecks. A leading `-` marks an outflow.
- **Columns** — at least 12, in this order:

  | # | Column | Used for |
  | --- | -------- | ---------- |
  | 1 | operation date | the transaction date |
  | 2 | payment date | — |
  | 3 | card | — |
  | 4 | status | rows marked `FAILED` are skipped |
  | 5 | operation amount | — |
  | 6 | operation currency | — |
  | 7 | amount | the signed amount used |
  | 8 | currency | — |
  | 9 | cashback | — |
  | 10 | bank category | stored, shown, and searchable |
  | 11 | MCC | stored |
  | 12 | description | categorization + display |
  | 13+ | bonuses, rounding, total | optional, ignored |

Lines with fewer than 12 columns, or an unparseable date or amount, are collected
as errors and reported back rather than silently dropped.

## Auto-categorization

Each category can carry a set of **keywords** (edit them from the budget grid).
The rules are a faithful port of the original spreadsheet's `FIND_CATEGORIES`:

1. Categories are split into **IN** and **OUT** rule sets by their group `kind`
   (income vs. expense).
2. A transaction's **sign** picks the rule set — a positive amount only matches
   income categories, a negative amount only matches expense ones.
3. The **first** category, in definition order, whose keyword is a
   case-insensitive substring of the description wins.

If nothing matches, the row comes in uncategorized and waits for you on the
Transactions page.

### Apply keywords to past transactions

Saving new keywords offers a preview. To reopen it, edit the category and choose
**Apply keywords to history**. This checks **all saved keywords** for that category
across all years, regardless of other categories’ keyword order. Only matching
expenses for expense categories or inflows for income categories are included.
Transfers, splits, hidden transactions and linked refund pairs are excluded.

Expand **Keyword conflicts** to see transactions matching another active category
of the same transaction sign. The totals include these rows, but **Apply** skips
them unless you select **Include conflicting transactions**. An existing assignment
on a conflicting row requires both checkboxes. Already correct rows never change.

By default, only uncategorized, non-conflicting matches change. Opt in to replace existing
assignments, including manual ones. **Skip** keeps your saved keywords without
changing past transactions.

## Deduplication

Every transaction has a content hash — `sha1(date | amount | description)`. A row
counts as a duplicate of another only when all three match. Dedup happens at two
levels:

- **Preview** flags each row that is already covered by the database, so you can
  see what would be skipped before committing.
- **Commit** re-checks on the server and never trusts the hash sent by the
  client.

The rule is count-based, not "collapse everything identical". For each hash, the
server knows how many copies the database already holds; on commit it skips that
many occurrences from the batch and inserts the rest. So if the database has one
`COFFEE −450` on a date and your paste has three, the first is skipped as a
duplicate and the other two are inserted.

The important consequence is that **re-importing an overlapping statement is safe
and idempotent** — committing the same paste twice inserts nothing the second
time, because by then the database already holds every one of those rows.

Note the flip side: genuinely repeated transactions **within a single fresh
paste** are all kept. If a statement legitimately lists two identical operations
(same date, amount, and description) and neither is in the database yet, both are
imported — the importer does not collapse them, since a bank statement can and
does contain true duplicates.

## The preview → commit flow

1. Open **Import statement** on the Transactions page, pick the **account** to
   import into (the last one you used is remembered), and paste the text.
2. **Preview** shows the parsed rows with their auto-assigned category, marks
   duplicates, and lists any parse errors.
3. **Commit** inserts the fresh rows onto the chosen account and reports how many
   were inserted and how many skipped.

An import run targets a single account. To load a second card or a cash export,
run the importer again with that account selected. Statement parsing itself is
still T-Bank-shaped; pluggable per-bank parsers are planned in issue #1.

## FNS receipts (My Receipts Online)

Select one transaction and choose **FNS receipt** next to the bank action in
the dock or in the row menu. Choose **Preview receipts CSV** and select
`receipts.csv` from `lkdr_parser` (UTF-8, up to 8 MiB). Preview sends the file
to the server for comparison across your accounts without saving receipts.
The table counts receipts with at least one match and, among those, receipts
with competing matches in either direction. Wider date ranges are diagnostic.

**Import receipts** saves metadata without linking by default. To opt in for
this import, check **Automatically link unique same-day matches**. This links at most one receipt
per transaction when both sides have a unique match on the same calendar day
and signed cashless amount in rubles. Purchases match debits, refunds match
credits. Transfers and hidden transactions are not matched automatically.
Both the transaction and account must be in RUB to link a receipt. The preview
counts cash-only receipts separately from linked or excluded receipts.
No transactions, balances, or categories change.

Use the same action to search available receipts, link or replace one, or
exclude it from automatic matching. Unlinking also excludes the receipt;
you can still select it manually. Reimporting the same receipt IDs preserves
these decisions. If an existing ID has different metadata, both preview and
import reject the entire batch. Check the conflicting export before retrying.

### SQLite rollback across revision 0043

Stop all writers. Use the SQLite CLI `.backup` command to take a full database
backup in a private location. Record the row count in `fns_receipts` and the
counts grouped by `manual` and `transaction_id IS NULL`. Verify `PRAGMA
integrity_check` returns `ok` and `PRAGMA foreign_key_check` returns no rows
on the backup. Only after verification, remove the live receipt rows and run
the downgrade. Keep the backup: the CSV cannot restore manual decisions.

After upgrading again, with writers stopped and the receipt table empty,
attach the backup as `archive`. Before restoring, compare `users.email_canonical`
for each archived user ID and `transactions.uid` for each linked transaction ID
against the live database. Stop on missing rows or any mismatch, including
changed account ownership. In one transaction run `INSERT INTO main.fns_receipts
SELECT * FROM archive.fns_receipts`, repeat the counts and foreign-key check,
and compare both directions with `EXCEPT`. Commit only if counts match and
neither comparison nor the foreign-key check returns rows; otherwise roll back.

## Automatic sync

Instead of pasting, an account can be connected to a **bank connector** and
synced on demand from the Accounts page. Unlike paste preview, sync can write
rows immediately, including from partial results. A fresh period request checks
for matching occurrences after account routing, then categorizes new rows.
Review the statement if descriptions or account mappings have changed.

[Choosing what to sync](sync-history.md) explains when to recheck a range,
resume a run or enable a schedule. Scheduling is off by default. See
[Configuration → Bank sync connectors](configuration.md#bank-sync-connectors)
for setup and security precautions.

Per-batch import logging with rollback and rule re-runs is planned in issue #22;
a richer multi-field rules engine (priorities, multiple actions, dry-run) in
issue #21.
