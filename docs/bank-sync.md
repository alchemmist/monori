# Bank sync: period contract and legacy baseline

Design for [#620](https://github.com/alchemmist/monori/issues/620), P0.
The baseline below is `8348579b`. This historical design predates the
[period API](api.md#manual-period-pilot). See the [support matrix](sync-history.md#support-matrix)
for current limitations.

## Decisions for the offline implementation

- Resolve intent once from an aware UTC snapshot in the adapter's IANA zone.
  `SyncPeriod` contains inclusive local dates; only explicit all-history may
  omit the start. Reject reversed periods and future dates. Convert to instants
  using local midnight through the next local midnight (exclusive), not fixed
  24-hour days. Recheck today even after success.
- `SyncPlan` binds the resolved period, snapshot, attempt and mapping version
  to one source account. Freeze it across challenges and retries. Split finite
  windows without gaps or overlap according to adapter limits. Explicit requests
  reread covered days. Proposed three-month preset: current month to date plus
  two preceding calendar months, not 90 days. Confirm the label before P1.
- Adapters declare selection mode (range, newest-first or cursor), timezone,
  window limit, history support and resume strategy. Keep browser iteration
  inside its worker. Emit numbered batches with rows, finite verified intervals,
  typed evidence and an optional private cursor. Filter dates before persistence.
- Evidence can be a verified export, explicit empty range, ordered crossing of
  the lower bound after reading all ties, confirmed history end or retention
  limit. A limit explains missing history; it does not prove earlier dates.
  Require evidence for the entire request to report complete or verified empty;
  open starts require a confirmed end of history. Report partial for a stall or
  safety cutoff, unsupported for incompatible capabilities, and failures as
  errors. Never infer coverage from row dates, `last_sync` or a legacy response.
- Introduce the typed entry point alongside `sync(since)`; keep no-body calls
  compatible without silently requesting all history. Neither real adapter's
  timezone, historical reach nor filtering has been verified live here.

## Legacy sequence: two linked accounts, challenge on A

```text
POST /connections/{id}/sync (no body) -> check owner, load linked accounts
  -> _sync_accounts -> runner.start(SyncRequest for A) -> sync(since)
  <- SmsRequiredError -> park connector; commit awaiting_sms + pending_account_id
POST /connections/{id}/sms -> check owner -> runner.resume(connection_id, code)
  -> _finish_account(A) -> COMMIT rows, batches, encrypted session, detection
  -> start(B) with updated session and B's own since check
  -> _finish_account(B) -> COMMIT
  -> _mark_connected -> COMMIT connection last_sync -> aggregate summaries
```

`_account_since` passes the connection timestamp only if a sync batch exists
for that connection and account. Even an empty or routed batch can qualify.
A second challenge parks B; resume reloads the account list and continues after
its pending ID. Earlier commits survive a later connector error (502); summaries
are not durable across requests. A missing parked login returns 409. An optional
encrypted login checkpoint is separate from transaction progress.

LocalRunner parks by connection ID without a TTL. RemoteRunner uses a private
service with a run token guarding replacement/cleanup, lazy 600 s pending expiry,
600 s HTTP timeout (10 s connect) and 5 s cancel timeout (2 s connect).
Playwright defaults to 45 s for navigation/actions; the worker's challenge queue
wait has no timeout. The worker removes its temporary profile in `finally`.

## Import audit and blocker for page commits

`routers/connections.py::_finish_account` calls
`ingest.drop_already_present` against user-wide `historical_day_counts` for
workbook, import, sheets and sync. It counts by day, signed amount and lowercase
alphanumeric words, ignoring account, card and time. Only surviving rows reach
card routing. A unique binding redirects; ambiguous or unknown tails stay on
the source. Ambiguous suffixes are reported even for a single card. Archived accounts are not eligible. An explicit transaction currency is preserved; a missing one inherits the destination account currency. Unsupported currencies abort the batch. Rules use the final destination and the winning action only. Pre-routing skips are charged to the source, even on an empty batch.

For each target, `commit_rows` independently discounts existing occurrences of
SHA-256 over `account_id|date|amount|description` (exact timestamp and text).
Target skips add to the first pass. `idx_tx_hash` is **not unique** in either
`server/schema.sql` or `server/postgres/0021_oidc_identities.sql`. The caller
commits all targets together per source, not per connection.

Offline REST tests simulate separate page commits with successive pulls. For
identical payments on an initially empty account:

| Copies per pull | Second pull inserted / skipped | Stored | Interpretation |
| --- | --- | --- | --- |
| 2 then 2 | 0 / 2 | 2 | Correct full replay |
| 1 then 1 | 0 / 1 | 1 | Replay indistinguishable from a second purchase |
| 1 then 2 | 0 / 2 | 1 | Both passes discount the same existing occurrence |

Do not commit independent pages under this algorithm. Before P6 separate batch
receipts, page overlap and stored multiplicity. Prefer stable source IDs; without
IDs reconcile complete days once and flag ambiguous overlaps. Keep coverage on
the source, not the routed target. Do not change uniqueness without migration tests.

The T-Bank synthetic statement spans adjacent dates across `since`. The Yandex
Pay fake replaces a viewport while retaining one boundary row: only the final
viewport is parsed. These tests characterize limitations, not desired behavior.
