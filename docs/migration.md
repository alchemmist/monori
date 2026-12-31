# Migrating from a spreadsheet

If you have been budgeting in a YNAB-style spreadsheet — the kind monori's own
Excel export produces — you can move your whole history into monori in one go:
category groups, categories with their keywords, every transaction, and the
budget grid for every year. No retyping.

The importer and the exporter share one format definition, so a monori export
re-imports cleanly: **export → import round-trips** groups, categories,
transactions and budgets. One field does not survive the trip: a transaction's
**comment** is written to the workbook and read back off it, but the importer
does not store it — re-importing an export leaves comments blank.

## Running a migration

1. Download your workbook as `.xlsx` (in Google Sheets: *File → Download →
   Microsoft Excel*).
2. Open **Settings → Migrate from spreadsheet** and pick the file.
3. Review the preview: how many groups, categories, transactions and budget
   cells were found, plus any warnings and unparseable rows.
4. **Map accounts.** The workbook only knows card markers (like `*2947`) or
   account names; monori asks which of your accounts each marker should land
   on. Create the accounts first if they don't exist yet.
   A marker that carries rows in more than one currency is asked about once per
   currency — `*2947 · USD` is its own line — and only accounts held in that
   currency are offered. Without a USD account there is nothing to pick, so the
   import stays blocked rather than filing dollars as rubles.
5. Pick a **budget policy** for cells that already have a value in monori:
   *Overwrite* takes the workbook's number, *Keep mine* leaves yours untouched.
6. Import. The result screen shows exactly what was created and what was
   skipped as a duplicate.

## Upload limits

Preview and commit accept up to **8 MiB** per `.xlsx` file by default. A
small file can still exceed the [workbook limits](configuration.md#workbook-upload-limits)
when unpacked. The archive limits include metadata. Structural checks follow
workbook relationships and count spreadsheet elements, not unrelated custom XML.
Linked comments count toward their worksheet’s grid even if the package manifest
omits their content type. Unlinked metadata still counts toward archive limits.
It counts rows through the last row position, and charges at least the rectangle
from A1 through the last row and column of each sheet. Stored cells and expanded
merged or linked ranges also count. Clear stray formatting far below or to the
right of the data and remove unused sheets from a copy, then export it again.
A rejected file makes no changes. If another import is using the last slot,
wait and retry rather than changing the file.

## How a workbook is read

There is one reader, and it never asks what kind of file it was handed. A
workbook is measured, not classified: every stage looks at what is actually on
the sheets and does the most it can with it. That is why the same code reads a
file monori exported and the hand-kept spreadsheet monori grew from, and why a
workbook that is a bit of both still works.

- **`Transactions`** — the only sheet a workbook must have. Columns are resolved
  by meaning, not position or language: an operation datetime (`Дата операции`
  or `Date`), a status, a signed amount, and optionally card, currency, bank
  category, MCC, description, `Monori Category`, `Account`, `Comment`. A row is
  read as long as it can say **when** it happened and **for how much**;
  everything else is a bonus.
    - The **amount** is what actually moved: *Сумма платежа* when the sheet has
    that column, the operation amount otherwise. One card operation split across
    categories repeats its full total on every part and carries each part's real
    share in the payment amount — sometimes as a formula (`=-48480+16990`),
    which is added up on import. Every part becomes its own transaction with its
    own category; only rows identical down to that share count as duplicates.
    - The **category** is copied literally. A workbook that names a category
    column in its header is taken at its word. The live spreadsheet doesn't name
    it and keeps two: what the keyword rules guessed and what actually counts —
    that guess accepted, or a label typed over it. Only the second is what its
    totals are built from, so of the unnamed columns between the last known bank
    header and the keyword table the reader takes the **fullest** one, which is
    that column in the live sheet and the only one in a monori export. A blank
    stays uncategorized: workbook keywords are saved for future imports and
    syncs, never applied retroactively to its historical rows.
- **`Categories`**, when a workbook states its structure outright — a table of
  `Sort Order`, `Category Group`, `Category`, `Keywords`, with `▲`/`▼` glyphs or
  an `IN`/`OUT` group table marking direction. Keywords (pipe-separated, like
  `lenta|okey`) come along and immediately power auto-categorization. Stated
  structure is believed: the year grids may then add budgets to it, but not
  invent categories it left out. A sheet by that name whose rows say nothing the
  reader recognizes counts as absent — the live spreadsheet has one of those.
- **Year sheets** (`2024`, `2025`, `2024_archive`, …) — the budget grid:
  categories down the side, `Budgeted / Outflows / Balance` per month. The
  header row is found by content, so it doesn't matter which row it sits on or
  whether it says `Budgeted` or `Бюджет`. Where no `Categories` sheet stated the
  structure, the grid's own sections supply it. Only *Budgeted* is imported as a
  budget, and only where it is non-zero; outflows and balances are derived
  values monori recomputes — but they are still read, because they are what a
  month without rows gets rebuilt from.
    - Every month block also states what was left unbudgeted the month before.
    At the first month that has any activity that number is the **opening
    balance** — money the spreadsheet was started with, which no row in it
    accounts for. It is imported as one transaction, dated the month before,
    so the running Available starts where the sheet starts and not at zero.
    - A year with an `_archive` sheet is read from that sheet alone: a plain
    sheet for the same year is a working copy of history and is ignored.
    - The year before the earliest live one is the **seam** — where the archived
    past hands over to the months that still have rows. Its December is where
    every carried-over balance is squared up (see the reconciliation rule
    below), and its successor's *Not budgeted* / *Не заложено* header cell
    fixes the running Available at that hand-over.
- **`DashData`** — derived analytics; ignored on import for the same reason.
- A category a row names that no sheet lists is still imported, on the income
  side if everything filed under it came in and the expense side otherwise.
  Dropping it would silently uncategorize that row.

Unknown sheets and unrecognized rows are skipped with a warning, never a
silent drop.

## What the importer guarantees

- **Idempotent.** Every transaction is hashed
  (`account|date|amount|description`), and rows whose hash already exists on the
  target account are skipped. The corrections the importer derives are computed
  from the workbook alone, so they hash the same way on a second run: running
  the same migration twice imports nothing the second time.
- **Merges by name.** A group or category that already exists in monori (same
  name, same group) is reused, not duplicated. Existing categories keep their
  keywords.
- **Resolves categories against your whole account.** A name the workbook's own
  structure doesn't list is still matched against every category you already
  have, ignoring case and extra spaces. Only a name that matches nothing is left
  uncategorized — reported, never guessed at.
- **Batched.** Each migration lands as an import batch per account, tagged as
  coming from a workbook. (Browsing and rolling back those batches is not built
  yet — see issue #22.)
- **Non-OK rows are skipped** (declined or held operations) and reported as a
  preview warning.
- **Reconciles the grid explicitly.** Every source row is copied unchanged.
  When the year grid's cached income, outflow or balance differs, the importer
  adds a dated correction transaction for the difference. This preserves
  hand-maintained adjustments such as `+10,000` in formulas and makes the
  imported grid equal the spreadsheet without rewriting its original rows.
- **Never doubles what a sync already delivered.** A workbook kept alongside a
  live bank connection describes the same operations the sync imported — often
  onto a different account than the sheet's card marker maps to, where the
  per-account hash cannot see them. A row whose calendar day, amount and
  description already exist among synced or imported transactions (on any
  account) is skipped and counted in the result. Manual entries never shadow a
  workbook row this way. The same rule guards syncs in the other direction:
  a connection whose per-account pulls overlap does not land the same
  operation once per account.
  Reconciliation runs month by month from the earliest sheet up to the last
  month with real activity — a row, a cached outflow, or income. Budgeted-only
  months beyond that are left alone: budgeting ahead is normal, and squaring up
  against a future month's carry residue would invent future-dated
  transactions.

## What the preview warnings mean

A warning is never a failure — it is the reader saying what it did with
something ambiguous. The ones a hand-kept workbook usually raises:

- **`Categories: no category rows recognized … structure taken from the year
  grids`** — the sheet named `Categories` is laid out in some other way, so the
  structure came from the sections of the year grids instead. The categories in
  the count above the warnings are the ones that will be created; nothing was
  lost.
- **`history: N transactions stand in for months …`** — those months hold no
  rows at all, only monthly totals; a spreadsheet kept for years usually has
  real rows for the recent ones and nothing but grid figures before that. One
  transaction per category per month stands in for them so those months still
  add up. They show up in monori as ordinary rows named after their category,
  dated the last day of the month. Which months these are is decided by whether
  any row is dated there, not by what their sheet is called.
- **`reconciliation: N adjustment transactions …`** — the year grid and its
  rows differed, so N explicit correction transactions were added. The source
  rows themselves were not changed.
- **`seam: N carry corrections at YYYY-12`** — the same thing at the hand-over
  between the archived years and the first one that still has rows: N
  corrections so every category starts the live era on the balance the
  spreadsheet says it had.
- **`N rows are already in monori …`** — raised on the result screen: a bank
  sync or an earlier import had already delivered these operations, possibly
  onto a different account, so importing them again would double them. They are
  counted as skipped.
- **`N rows carry no category in the sheet …`** — raised on the result screen.
  These are the rows the spreadsheet never filed anywhere, usually transfers
  between your own accounts; its own totals leave them out too, so the budget is
  unaffected. They arrive in monori uncategorized, which on a long ledger can be
  a fifth of everything.
- **`N category names in the sheet match nothing in monori`** — raised on the
  result screen, not the preview: those rows were imported uncategorized rather
  than filed under a guess. This includes names that only match categories of
  the opposite direction. Re-running the
  migration will not fix them: the rows already exist and get skipped as
  duplicates, so categorize them in monori instead.
- **`opening balance: N was already there …`** — the spreadsheet's first month
  with rows did not start from zero, and nothing in the sheet says where that
  money came from. It is imported as a single transaction dated the month
  before, so Available carries forward from the same point the sheet does.
- **`verify: the sheet's own Available differs …`** — the sheet's running
  Available versus the one recomputed from everything imported. Every row,
  budget and carried balance is imported exactly as the sheet has it, so a
  remaining gap is the sheet's own header arithmetic: a gap that grows only in
  months with overspending is a formula that stopped subtracting it. monori
  applies the envelope rules consistently, and does not fabricate income to
  match a figure the spreadsheet computed wrong.
- **`Transactions: N rows in USD`** — see the currency rule in step 4 above.

## Limits

- Amounts keep their face value and are never converted: a row in USD goes to a
  USD account as 95.78 USD. Cross-currency arithmetic (a single total across
  accounts in different currencies) is still out of scope.
- Transfers between accounts arrive as two ordinary transactions — link them
  in monori afterwards if you want them netted out of analytics. Unlike a
  statement import, a migration does not run transfer detection for you:
  the grid has just been reconciled against the spreadsheet, and linking a pair
  moves its categories aside, which would quietly take that money back out of
  the budget you just matched.
- Where the spreadsheet disagrees with itself — a Balance its own Budgeted and
  Outflows do not add up to, an Available its own header cells do not make —
  monori follows the balance the sheet displays and carries forward, and
  recomputes the totals from it. It will not reproduce a figure the spreadsheet
  computed wrong. `scripts/verify_migration.py` imports a workbook into a
  throwaway database and lists every such cell, marking the ones where the sheet
  contradicts itself.

## Backfill historical refunds from bank references

Schema 0033 does not guess which purchases were refunded. The historical ledger
has no bank operation IDs. A merchant, an amount, a category or even a unique
ledger hash **does not establish a refund**. Without authoritative references,
leave the assignments untouched and use **Mark as refund** when appropriate.

For an offline backfill, first back up the database and stop other writers.
Prepare a private JSON file for one owner and account, using a complete trusted
bank export that explicitly identifies each refund's original operation:

```json
{
    "user_id": 7,
    "account_id": 12,
    "operations": [
        { "bank_id": "purchase-1", "ledger_hash": "<64 lowercase hex characters>" },
        {
            "bank_id": "return-1",
            "original_bank_id": "purchase-1",
            "ledger_hash": "<64 lowercase hex characters>"
        }
    ]
}
```

Use the actual bank IDs, not generated IDs. Compute `ledger_hash` for each
bank row with `monori.server.app.importer.tx_hash(account_id, date_iso,
amount_kop, description)` using the exact import normalization. The tool trusts
the supplied mapping; it cannot authenticate the file or reconstruct bank IDs.
Do not commit the file or put its contents into logs.

Set only `MONORI_DB` (existing SQLite file) or `MONORI_DATABASE_URL` (PostgreSQL).
Run with the server installed, first without and then with `--apply`:

```sh
python -m monori.server.app.backfill_refunds /private/references.json
python -m monori.server.app.backfill_refunds /private/references.json --apply
```

The preview counts eligible links without writing. Apply rechecks under the
application write lock and inserts `refund_links` atomically. Both transactions
must map uniquely, belong to the same account and already have the same expense
category. Splits, transfers, adjustments, stale hashes and existing links are
skipped. A group exceeding the remaining purchase amount is skipped as a whole.
Rerunning does not duplicate links. No operation is recategorized.

### Workbook amount precision

For ordinary decimal text (up to 18 whole digits and two fractional digits)
and simple addition/subtraction formulas made of those terms, the importer
sums integer kopecks. This applies to formula **text** reaching the parser;
for Excel formula cells the reader uses cached values, not an Excel evaluator.
Integer cells are scaled without conversion to floating point. Non-finite
numeric text is not an amount. Floating-point Excel cells may already have
lost precision; this does not repair them or change legacy fractional-kopeck
rounding. Month-end stamps include December 9999.

Workbook preview and commit reject transactions and budget cells outside
±9,007,199,254,740,991 minor units before writing any rows. This is the same
browser-safe integer range as manual entries, not the wider SQLite limit.
