# Adding a bank connector

Start offline. The smallest useful test proves one window, not a login to a
real bank. Keep the provider's page navigation inside the adapter. The API
owns account routing, duplicate accounting, coverage, receipts and the ledger.
See the [support matrix](sync-history.md#support-matrix) before making any
claim about a bank.

## Run a minimal example

From the repository root, prepare the test environment:

```sh
uv sync --locked --group test
```

Run this example with `uv run --locked --group test python` or save it as a
local script. The fixture's entire statement is known, so a period without a
matching row really is empty. It is not registered and does not open a bank.

```python
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod


class Sample(base.Connector):
    bank = "sample"
    kind = "fixture"
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("UTC"), selection="range", history="unknown", resume="window"
    )

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert plan.period == window
        day = date(2024, 2, 29)
        row = base.SyncRow(day.isoformat(), -200, "Tea", "Food", "", "")
        rows = (row,) if window.contains(day) else ()
        return SyncBatch(window=window, rows=rows, evidence="export" if rows else "empty")


source = Sample({}, account_ref="fixture")
snapshot = datetime(2024, 3, 1, 12, tzinfo=UTC)
week = PullPlan.resolve("last_7_days", snapshot, source.capabilities)
month = PullPlan.resolve("this_month", snapshot, source.capabilities)
assert source.pull(week, week.period).rows[0].amount == -200
assert source.pull(month, month.period).status == "empty"
```

For the integration path, use `CursorBank` in `server/tests/cursor_bank.py`.
The `path` fixture in `server/tests/integration/test_cursor_bank.py` calls
`monkeypatch.setitem(base.REGISTRY, (cls.bank, cls.kind), cls)` with the
fixture class. It links a synthetic account and exercises both the
local runner and the real private HTTP routes in process. Do not register test
banks in the production loader.

For a production adapter, choose a unique, stable `(bank, kind)`, decorate the
class with `@base.register` and import its module in `_load_builtin_connectors`
in `server/app/connectors/base.py` on both API and worker. Declare
`connection_params` for login fields and `account_params` for the bank account
locator. Do not put credentials in the locator. Use `single_source = True` if
the connector cannot distinguish accounts. Implement the standard `sync(since)`
path separately before exposing a connector: the default button does not call
`pull`. Never claim verified dates from a legacy response.

## Define the period contract

1. Set `SyncCapabilities` from observed source behavior. Start with
   `history="unknown"`. Do not infer a maximum range from a single export.
2. Use the supplied `PullPlan` and the exact `window` for this delivery.
   The snapshot is frozen before sign-in. Do not resolve presets again after a
   challenge. Bank dates are inclusive. `window.utc_bounds(zone)` converts
   local midnights to a half-open UTC interval; a day can span 23 or 25 hours.
3. Normalize operations to `SyncRow` with a bank-local ISO date, signed integer
   minor units, description, bank category, MCC and card field. Keep distinct
   identical purchases. Reject wrong account, currency or statement identity
   rather than guessing. Filter to the requested dates before building a batch.
4. Return `SyncBatch` with the original window. Use `export` for an authoritative
   complete statement, `empty` for confirmed absence, or `crossed_start` only
   when continuous ordered traversal proves the interval. Use no evidence or
   `retention_limit` for partial delivery. Fail on lost authentication or an
   ambiguous account; do not silently switch sources.

| Source | How to read | What to prove |
| --- | --- | --- |
| Range CSV | `selection="range"`, `resume="window"`. Seek by account and timestamps. Check redirects, header, truncation and operation dates. | Compare adjacent exports and a known empty range. An echoed URL or valid header is insufficient. |
| Lazy feed | `selection="newest_first"`, `resume="replay"`. Read before scrolling, reconcile overlaps, check filters and preserve all ties on a day. | Prove order, continuity and the lower boundary. A recycled list, repeated count or stopped scroll is not terminal evidence. |
| Cursor API | `selection="cursor"`. The example uses `resume="replay"` and keeps cursors private to one pull. | Bind each page to account, period and export ID. Reject loops, changed IDs or contradictory completion. Only a terminal page closes the statement. |

The public archive path additionally requires `history="verified_end"`,
`archive_boundary=True`, one bounded pull and independently authenticated
`archive_start` with `history_end`. Do not derive a start from the oldest row,
an empty page, or a guessed retention period. See the [archive API](api.md#verified-archive-pilot).

## Bound work and handle sign-in

- A single typed batch is limited to 10,000 rows and 8 MiB of serialized batch
  data. An oversized ordinary result becomes empty **partial**, not verified
  empty. Archive and streaming modes reject it. Set adapter-specific budgets
  for time, pages and bytes before allocating large results.
- For independent range requests, declare `max_window_days` only if you can
  seek and resume by window. For a replayable newest-first stream, declare
  `stream_days` and implement `pull_next`. Finish whole days. The worker keeps
  one unacknowledged batch; the API acknowledges only after database commit.
  Do not treat arbitrary page fragments as independently durable. See the tests in
  `server/tests/integration/test_sync_stream.py`.
- Use the supplied encrypted-at-rest session via `self.session`. Replace it
  with the refreshed JSON state, not a browser object. For interaction raise
  `SmsRequiredError(ConnectorChallenge(...))` and implement `resume_pull(plan,
  code)` on the same worker. Questions can request a code, PIN, CAPTCHA or
  account choice. A new question invalidates the previous challenge ID.
  Never persist answers. Keep Playwright on its owning thread; make `close()`
  safe before start, after cancellation and on repeated calls.
- Leave `scheduled_session` false unless the adapter can use a cached session
  with empty credentials and stop for user input without attempting login.
  Only explicitly safe [temporary reads](development.md#temporary-provider-failures)
  may retry. An ambiguous timeout is not such a signal.

## Run the offline contract

```sh
.venv/bin/pytest -q \
  server/tests/unit/test_sync_periods.py \
  server/tests/unit/test_sync_runner.py \
  server/tests/unit/test_sync_service.py \
  server/tests/integration/test_manual_sync.py \
  server/tests/integration/test_sync_stream.py \
  server/tests/integration/test_cursor_bank.py \
  server/tests/integration/test_history_contract.py \
  server/tests/integration/test_tbank_period.py \
  server/tests/integration/test_yandex_period.py
```

To add a provider to `server/tests/integration/test_history_contract.py`,
register the class in `adapter`, replace only its transport in `page` and
check requests in `_check_read`. Set the expected evidence explicitly. Compare
per-account, daily signed amounts **with multiplicity** for a leap day, six
years, a replay, a week and an empty interval. Verify coverage separately.
The shared replay also binds the same synthetic source reference on two
independent connections. January–February and February–March arrive in
opposite orders: each account must retain both identical debits and the
credit for every month. Run `test_overlapping_account_replay` for this check.
For failure examples see `test_interrupted_statement_restarts_from_first_page`
(cursor expiry or a changed export) and `test_login_redirect_during_history_read`
(Yandex Pay session loss). Both exercise local and remote workers offline.
Then inject a stall, an expired session, a changed source, a lost response
and a failure either side of commit. A retry must not duplicate saved rows.
For picker changes, follow the offline browser journey in `web/e2e/README.md`.

## Live verification checklist

This is a checklist for a separately authorized pilot, not part of CI.

1. Obtain the owner's explicit agreement on the bank, accounts, dates,
   isolated database and allowed writes. Agree on access and retention.
   Verify a restore before production use. Disable schedules and competing
   syncs. Never start with a production database.
2. Use Monori's headless worker, with debug captures off. Enter secrets and
   answers only through Monori. Stop if the source, card or period is unclear.
   Never bypass bank verification or start another login in parallel.
3. Within the approved scope compare one day, a week, an older month, adjacent
   periods and an empty interval against the bank. Verify timezone, currency,
   daily debit and credit counts and totals, and duplicate multiplicity locally.
   Repeat a stable week; explain differences before widening the test.
4. For T-Bank check the selected account, operation versus payment dates,
   export bounds and size caps. For Yandex Pay check the Pay card filter,
   recycled views, year boundaries and reliable termination. Verify the other
   connection's rows and sync state are unchanged. Do not try unsupported
   archive or resume scenarios by overriding capabilities.
5. Report only adapter version, scenario, pass/fail, evidence type and remaining
   limitations. Never publish account identifiers, personal dates, amounts,
   URLs, codes, cookies, HTML, screenshots, traces, HAR files or database copies.
   Stop the pilot, disable its flags and follow the agreed retention plan.

## Check a recycled browser view

The default test suite does not require an installed browser. With the test
dependencies above and Playwright Chromium installed, run the additional
browser contract explicitly:

```sh
.venv/bin/pytest -q server/tests/sync_dom.py
```

This test uses an offline `about:blank` document, blocks service workers and
aborts network requests. It replaces three links with three different nodes
on the first scroll. The reader must keep the first view's credit, count both
identical debits on the lower day and stop before the older payment. A busy
or stalled view must not close that day; losing the card filter must fail.
This verifies browser parsing and navigation logic, not the live bank's DOM.
