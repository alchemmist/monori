# Choosing what to sync

Open **Accounts → Actions → Connect bank** for a new connection, or **Bank
sync** for an existing one. In this UI, for T-Bank, **only the account you opened** is synced.
Check its bank reference. Other accounts sharing the login are not downloaded,
and card tails do not move rows out of this account. Start a separate sync
from another account to import its statement. T-Bank requires date selection;
other connectors may sync all accounts linked to the login.

API clients: do not infer scope from the open tab. Without `accountId` the
server selects all linked accounts. Explicit selection uses the local account ID
and is T-Bank only. Each selected T-Bank account needs a bank reference.

The tab opens with **Last day** when date selection is supported. Otherwise it
uses **Standard sync**. It runs the connector's usual import without
a date request. It does not promise a full archive or an incremental read.
Upgrading an existing connection does not download older statements, mark
old transactions as verified or turn on a schedule. If a date picker is absent,
use the standard action or [import a statement](importing.md).

## Which action should I use?

| Goal | Action | What happens |
| --- | --- | --- |
| Check a particular week, even if imported before | Start a new sync with **Last week** or type dates in **Sync period** | Reads the requested dates again. A new read can find late postings. |
| Bring a verified account up to date | **Incremental refresh** → **Preview dates** | Revisits the end of continuous verified history, then reads through today. Check each account's dates before confirming. |
| Repair a gap in an older month | **Fill next gap** → select dates → **Preview dates** | Requests the earliest uncovered interval per account. Skips covered accounts. Check again for further gaps. |
| Finish an interrupted download | **Resume sync** | Keeps the original dates and skips saved deliveries. It may ask you to sign in again. |
| Finish a live login | **Continue sign-in** | Retrieves the current question. Enter the answer only in Monori. |
| Read the entire archive a bank can prove | **All time** | The bank must confirm the inclusive start for each account. This is not necessarily the account opening date. For T-Bank and Yandex Pay, this shortcut instead fills a finite range from January 1, 2000 through today. The bank may truncate it; results remain partial. |

In **Sync period**, type `DD.MM.YYYY — DD.MM.YYYY` (separators are automatic)
or open the calendar with the icon and select two days. Shortcuts only change
the selection. **Reset** selects Last day for T-Bank and standard sync otherwise.

Dates are inclusive in the bank's timezone. **Last day** is today, **Last week**
is seven days including today. **Last month** is the full previous calendar month
and excludes today. **Last year** covers the trailing twelve months through today,
not the previous calendar year.
Dates stay fixed through a login challenge.
Today's statement can change after the sync finishes.

A verified baseline requires a complete or confirmed empty period ending on
the bank's day of the request. The last transaction and **Last sync** are not
proof. If an account lacks a baseline, request a period ending today on a
source that can verify it. A partial response will not unlock refresh.

For example, if March 1–7 and March 11–14 are verified and the baseline starts
on March 1, the gap is March 8–10. With the default three-day overlap, refresh
starts on March 5, not March 12. Once the gap is verified, it starts on
March 12. Use a fresh explicit range for corrections older than the overlap.

## Reading the result

- **Complete** means the connector supplied evidence for the entire requested
  period at the time of the read. **Empty** means it confirmed no operations
  in that period. Neither guarantees the bank will never revise its records.
- **Partial** means some in-range rows may already be saved but completeness
  is unknown. A blank page is not proof of an empty statement. Start a **new**
  request, preferably for a shorter period, to recheck a saved partial result.
  Replaying the same request returns its saved result instead.
- **Connected** describes sign-in. Saved and skipped counts describe imported
  rows, not coverage. Two identical purchases can both be real. Compare the
  statement by day, debit and credit, not just by closing balance. Changed
  descriptions or routing may need manual review.

Collapse the bank sync tab to keep working while the request runs. Switching pages does not close it.
Only the account ID is saved with the tab, not login details or answers.

For background runs, closing the tab does not stop work. Reopen **Bank
sync** to see saved counts. **Stop** cancels remaining work; it does not undo
saved batches. An expired session or a restarted worker can require another
confirmation. Never send codes, passwords, PINs or CAPTCHA answers in chat.

## Support matrix

These are implementation limits and offline observations, **not verified
bank retention policies**. The browser connectors automate web interfaces;
they are not official bank APIs. Experimental modes are off by default.

| Source | Account and dates | What can be saved | What remains unknown or unavailable |
| --- | --- | --- | --- |
| T-Bank browser | One bank account number per linked account. Finite CSV or experimental scrolling DOM reader; assumes Europe/Moscow. | Rows filtered by operation date. Even a header-only export is partial. | Live parameter handling, timezone, export caps, depth and empty evidence are unverified. No verified refresh, archive or schedule. |
| Yandex Pay browser | Link one local account to the Pay card. Optional newest-first reader; assumes Europe/Moscow. | Reads before scrolling. Keeps whole observed days and withholds an unfinished trailing day. Always partial. | Live order, link stability, year labels, history depth and end markers are unverified. No verified refresh, archive or schedule. |
| FNS My Receipts | One login across accounts; finite foreground periods in Europe/Moscow. | [Receipt matching and optional schedules](importing.md#fns-receipts-my-receipts-online) after sign-in. | Not a bank statement or proof of ledger coverage. |
| Cursor example (tests only) | One synthetic statement per source, UTC. | Verified finite pages, empty statements, incremental refresh and opt-in schedules. | No real authorization, durable page cursor or archive boundary. |
| Bounded archive example (tests only) | Independent start per synthetic account. | Verified archive in a single bounded response, including empty history. | No real bank or unlimited stream. |

Yandex ID normally asks for six digits. If the next SMS is for Yandex Pay but
Monori still shows the six-digit field, choose **Use 4-digit Yandex Pay code**
and enter the four digits. Switching clears the field without requesting another
SMS. The Pay PIN is a separate step.

The Yandex Pay pilot stops after at most 200 views or a 120-second read
budget per pass, with one restart for a date change. These safeguards do not
prove the earliest available date. A short historical request can still
require scrolling past newer activity. The T-Bank pilot returns an empty partial
result for a file larger than 8 MiB. Both pilots have been tested with synthetic data only.

## Automatic refresh

Only eligible linked connections offer **Automatic sync interval**. Select
6, 12 or 24 hours and press **Enable schedule**. Selecting an interval alone
changes nothing. Use **Update interval** to save a change. While the panel is
open, it checks the schedule when a run or retry is due and every 30 seconds
while the run is active. A failed status check retries after 30 seconds; it does
not repeat a save or removal. These checks do not start a sync. If another tab saved
a new interval, the selector follows it unless you have an unsaved edit.
Removing a schedule clears that edit.

The first run waits a full interval. The next time is shown
in your device's timezone; the bank calendar still determines the dates.

If a read is temporarily unavailable, Monori can schedule up to three safe
retries. A request for confirmation, incomplete result or uncertain failure
pauses automatic refresh. Open Monori, check progress, finish sign-in or
sync manually, then enable the schedule again. **Remove schedule** revokes
future runs, not an active import. You can remove a saved schedule even if
the administrator has paused the scheduler.

See [operator setup](configuration.md#bank-sync-connectors), the
[period API](api.md#manual-period-pilot) and the
[connector guide](connector-guide.md) for technical limits and verification.

## Experimental interface sync and transaction links (#668)

For a local test deployment with schema 0036, set `MONORI_MANUAL_PERIODS=1`
and `MONORI_TBANK_RANGE_PILOT=1` on the API and worker.

For **All time**, the worker first observes completed operations responses while
scrolling the bank's own history page. Both history routes support grouped
and batched JSON results. The scan is bounded to six minutes with a five-second
idle stop. Aggregate counters in `archive_scan` and `statement_links` distinguish
missing responses, rejected rows and unmatched statement entries. It does not replay requests or store response
bodies. Only posted operations for the requested account with a valid ID and
timestamp can supply links. Overlapping pages are deduplicated and conflicting
references discarded. If no supported operations appear, it falls back to the DOM.

T-Bank sync reads the operation list in the browser by default. If no rows
appear, it opens the dedicated `/mybank/operations/feed/` route once with
the same account and dates. If both views are empty it returns to the original
page for CSV export without links. The reader
checks account and dates and samples before scrolling. For rows without links the reader clicks the operation, waits for the bank's
operation ID and timestamp, closes the detail and verifies the original URL.
This does not require a `data-interactive` marker. An explicitly disabled row
is not clicked. Rows missing a day require a validated detail timestamp.
An initial SSO error before credentials are submitted allows one fresh home
navigation; submitted login challenges are never automatically replayed. For anonymous rows the reader retains the largest number of
identical occurrences seen together; repeats split across views can be missed.
The reader stops after five idle reads, 200 views or 120 seconds. For **All time**
(the calendar range starting on January 1, 2000), or if a period hits the view or
time budget, the worker exports the statement with the original account and dates.
Only statement rows are imported. Links already read are attached to unique matches
by timestamp, amount, currency and description with compatible card and MCC.
A clipped statement cannot prove complete coverage. Transactions whose details
were not opened can still lack links.

T-Bank and Yandex Pay links are available automatically when the bank provides
a recognized operation reference. Select one linked transaction to see the bank
icon in the transaction actions. It opens the operation in a separate tab using
your own bank session. Transactions without a reference show no bank icon.
Replaying a period can fill missing links on existing rows, including imports.
Only unique matches on the same account, day, amount and normalized description
with compatible currency, card and time are eligible. Repeated payments can
match by card or non-midnight time when unique in both directions. Existing links are preserved.
To cover older dates, sync those periods too.
The Pay history link allows only `filterId` and `modal`;
these are navigation data, not a stable deduplication key. Offsite links,
fragments and extra parameters are rejected. For interactive T-Bank rows the worker opens the detail sheet, reads only
`operationId` and `operationTime`, then closes it and checks the original
account and dates. The new tab does not require the account number or a
copy of the worker session. Opening individual details adds time to the sync.

With Chromium installed, run `MONORI_TEST_CHROMIUM=1 python -m pytest -q
server/tests/integration/test_tbank_dom.py` for an offline browser test. It
intercepts all page requests, replays a virtual list and switches back to CSV.

### Live route verification

Before enabling a bank icon, check whether a detail page survives navigation.
In a local development environment with Playwright Chromium installed, run
`python scripts/probe_bank_links.py tbank` or `python scripts/probe_bank_links.py yandex_pay`.
Use a test account. Sign in only inside Chromium, never in the terminal.
Follow the prompts in the same tab, returning to the list between A, B and A.
The probe compares addresses in memory and reports only which URL components
vary and whether each destination appeared once in the initial list. Do not
share raw URLs, browser logs, statements or credentials.

A candidate is not proof. Independently confirm that a clean link without
session data opens the same operation in another authenticated session. If a
popup has no address, leave the feature unavailable for that bank. For Pay,
verify the exact anchor on the parsed payment, not just scroll overlap. For
T-Bank, look for a common operation identifier in the CSV and the detail route;
never match by list position, amount or date alone. Before shipping, persist
only the validated bank and opaque operation identifier on the inserted row,
construct links from fixed bank routes and omit ambiguous matches on replay.

For T-Bank midnight headings, the worker uses the detail link's `operationTime`
in Moscow time when it falls on the heading day or the preceding day. The
requested period is applied to the resulting operation date. Replays also
consider older links saved under next-day headings without rewriting ledger
dates or merging existing transactions.
