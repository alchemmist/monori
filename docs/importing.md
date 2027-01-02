# Importing statements

Upload a CSV statement to review proposed destinations, categories and
duplicate flags before committing. The API receives decoded text. Import is
CSV-only: rows are routed by the card tails configured on each account, or
assigned to an account per row in the review tab. There is no paste entry, no
remembered last account, and no prompt to bind a new card tail during an
import — configure card tails on the account instead.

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
  | 3 | card | account routing |
  | 4 | status | rows marked `FAILED` are skipped |
  | 5 | operation amount | — |
  | 6 | operation currency | — |
  | 7 | amount | the signed amount used |
  | 8 | currency | settlement currency |
  | 9 | cashback | — |
  | 10 | bank category | stored, shown, and searchable |
  | 11 | MCC | stored |
  | 12 | description | categorization + display |
  | 13+ | bonuses, rounding, total | optional, ignored |

For named columns the importer uses the payment amount and currency, not the
original foreign purchase amount. When only operation columns are available,
check the currency before importing. A blank currency or one differing from the selected
account blocks the entire commit. No exchange rate is guessed. For older
imports, compare the ledger and reconciliation adjustments with the original
bank statement before making corrections.

Lines with fewer than 12 columns, an unparseable date or amount, or an unsupported
settlement currency (for example `840` instead of `USD`) are reported as parse
errors and excluded from preview. This includes impossible calendar dates and
times such as `29.02.2023` or `24:00:00`. Such rows also produce row errors
in the workbook transaction sheet rather than interrupting the entire preview.
Review those errors before importing the rest.

## Auto-categorization

After routing, the first compatible [custom rule](https://github.com/alchemmist/monori/blob/main/docs/rules.md) wins. Its optional
comment is shown before commit. Manual changes take priority. If the account
changes, review the refreshed prediction before importing. An ambiguous card
suffix or currency mismatch needs an explicit compatible destination.

If no custom rule matches, monori checks the **keywords** you can edit for each
category in the budget grid.
The fallback follows the original spreadsheet’s `FIND_CATEGORIES`:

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
of the same transaction sign, including a different custom-rule winner. The totals include these rows, but **Apply** skips
them unless you select **Include conflicting transactions**. An existing assignment
on a conflicting row requires both checkboxes. Already correct rows never change.

By default, only uncategorized, non-conflicting matches change. Opt in to replace existing
assignments, including manual ones. **Skip** keeps your saved keywords without
changing past transactions.

## Deduplication

Statement identity uses the account, timestamp, signed minor-unit amount and
exact description. The original import identity is retained after edits. Dedup
happens at two levels:

- **Preview** flags each row that is already covered by the database, so you can
  see what would be skipped before committing.
- **Commit** submits the complete reviewed statement, including flagged rows.
  The server recalculates the hashes and checks stored counts under a write lock.
  Do not remove flagged rows from the request: they are needed for counting.

The rule is count-based, not "collapse everything identical". For each hash, the
server knows how many copies the database already holds; on commit it skips that
many occurrences from the batch and inserts the rest. So if the database has one
`COFFEE −450` on a date and your statement has three, the first is skipped as a
duplicate and the other two are inserted.

The important consequence is that **re-importing an overlapping statement is safe
and idempotent** — committing the same statement twice inserts nothing the second
time, because by then the database already holds every one of those rows.

Note the flip side: genuinely repeated transactions **within a single fresh
statement** are all kept. If a statement legitimately lists two identical operations
(same date, amount, and description) and neither is in the database yet, both are
imported — the importer does not collapse them, since a bank statement can and
does contain true duplicates.

## Statement batches

Each account that receives new rows in a commit gets its own batch. In the
coffee example above, the new batch records two inserted rows and one skip.
The earlier purchase keeps its original batch. A replay that adds nothing
creates no batch. Statements imported before batch tracking are not backfilled.

These records do not advance bank sync or prove that a period is complete.
An import history page, rollback, coverage gaps and per-batch rule re-runs
are still planned in issue #22.

## The preview → commit flow

1. Open **Import** on Transactions and choose a CSV file (nonempty, up to
   5,000,000 bytes). The browser tries strict UTF-8 then Windows-1251.
2. Review routing by card, parse errors and duplicates. Set destinations per
   row or use the bulk account selector where currencies permit. Every row
   needs a compatible account. Recheck predictions after changing accounts.
3. Commit the complete review. One submission may target multiple accounts.
   Compare inserted and skipped counts and review transfer suggestions.

## FNS receipts (My Receipts Online)

Open **Transactions → FNS receipts**. Enter the phone number you use for
My Receipts Online, review the FNS consent linked in the dialog and start sync. Complete the CAPTCHA and enter the SMS code in Monori. Sign-in
runs in the sync worker's browser. The server stores the phone number and
session encrypted. No external exporter or file upload is needed. This is
one connection across your accounts, not a replacement for a bank login.

If a CAPTCHA refresh click times out, Monori retries the click once only if
it can still see the same puzzle. If the click fails again or no new image
appears, restart sign-in. A refresh never submits a text answer.

If FNS declines to start SMS verification, wait a few minutes before signing
in again. A visible code form does not guarantee a new challenge. In sync
logs, `fns_sms_start` identifies the request for a code and `fns_sms` the
verification step. HTTP 422 during verification does not by itself establish
that the code was mistyped or that FNS was offline.

The first sync requests the last 30 calendar days. An incremental sync reuses
the saved session and tries to renew it if FNS rejects the access token.
It starts seven days before the last successful incremental sync to catch
late arrivals. Receipts already imported count as skipped, not new. For
example, ten unchanged receipts and one new receipt add just one receipt
and leave existing links intact.

If scheduled sync is enabled on your server, you can opt in after a successful
sync. Scheduled reads use the saved session without sending your phone number
to the worker. If sign-in is required again, sync manually and re-enable the
schedule. Disconnecting removes the login, not your saved receipt decisions.

Monori saves receipt metadata without linking by default. To opt in, check
**Automatically link unique same-day matches**. This links at most one receipt
per transaction when both sides have a unique match on the same calendar day
and signed cashless amount in rubles. FNS reports operations from the seller's
perspective: purchases (1) and expense returns (4) debit the customer's account;
purchase refunds (2) and expenses paid out by the seller (3) credit it. Transfers and hidden transactions are not matched automatically.
Both the transaction and account must be in RUB to link a receipt. The sync
summary counts cash-only receipts separately. Wider date ranges are diagnostic
only. A later sync can match a saved receipt after the bank transaction arrives.
No transactions, balances, or categories change.

Below the sync summary, **Unmatched receipts** lists saved receipts from all
periods, newest first. It includes ambiguous and cash-only receipts and unique
matches you haven't linked. Linked and excluded receipts stay out of the list.
When you link or exclude a receipt in the same browser tab, the open list
refreshes and shows the first 50 outstanding receipts again.
After closing the tab or reloading, open **Transactions → FNS receipts → Review
unmatched receipts**. You don't need to sync or sign in to FNS again.

Select a transaction and choose **FNS receipt** in the dock or row menu to
search receipts, link or replace one, or exclude it from automatic matching.
Unlinking also excludes the receipt; you can still select it manually.
Sync preserves these decisions. If an existing ID has different metadata,
Monori rejects the entire batch without advancing the last sync time. The
error and server logs omit receipt IDs. Compare receipts from the sync period
in My Receipts Online with the saved entries in **FNS receipt**, then retry
manually. If the conflict persists, report it without sharing receipt details.

### SQLite rollback across revision 0044

Stop all writers. Use the SQLite CLI `.backup` command to take a full database
backup in a private location. Record the row count in `fns_receipts` and the
counts grouped by `manual` and `transaction_id IS NULL`. Verify `PRAGMA
integrity_check` returns `ok` and `PRAGMA foreign_key_check` returns no rows
on the backup. Only after verification, remove the live receipt rows and run
the downgrade. Keep the backup: a new sync cannot restore manual decisions.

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
synced on demand from the Accounts page. Unlike statement preview, sync can write
rows immediately, including from partial results. A fresh period request checks
for matching occurrences after account routing, then categorizes new rows.
Review the statement if descriptions or account mappings have changed.

[Choosing what to sync](sync-history.md) explains when to recheck a range,
resume a run or enable a schedule. Scheduling is off by default. See
[Configuration → Bank sync connectors](configuration.md#bank-sync-connectors)
for setup and security precautions.
