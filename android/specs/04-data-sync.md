# 04 — Consistency and recovery

## Read model

Start with authenticated full JSON GET /api/snapshot. Publish a coherent validated revision, never half of two responses. Keep the last known good state on transient read errors with stale labelling. Track completeness explicitly. `light=1` is a recent window, not the entire ledger. Never calculate whole-history balances or analytics from it. Check `transactionsTotal` semantics for hidden rows. Consider /api/budgets/view or negotiated binary light responses only after correctness and profiling. Never request a format the decoder cannot handle.

## Foreground updates

- Capture the opaque X-Monori-Cursor with its snapshot. Maintain one foreground long poll per active session via /api/changes?since=... with URL encoding and a read timeout longer than 20 seconds. On refresh=false advance the cursor; on true fetch authoritative state and its cursor. Never skip invalidations on failed refresh. Stop polling in background; refresh on resume and offer manual refresh because not every server change emits a notification.
- Coalesce invalidations, guard against out-of-order results, retry reads with bounded exponential backoff and jitter, respect Retry-After/429. Avoid tight loops if headers are missing or an older server lacks polling. If using X-Monori-Tab, still reconcile own writes explicitly. No background polling service.
- Writes: disable double submit, preserve editor input on failure, distinguish acknowledged write from reconciliation failure. Create returns an ID in many routes; verify actual response per operation. On success refresh related views without requiring app restart. Never automatically replay non-idempotent financial writes after a timeout, process death or connection loss. Check HTTP client retry behavior. Show 'outcome unknown', refresh and guide verification before resubmission. Never present a stale draft as merged if remote data changed.

## Offline policy

First deliver correct online writes. Then support read-only last successful data with encrypted app-private storage, atomic replacement, schema version, timestamp and visible offline banner. Fail closed if data cannot be decrypted or session eligibility cannot be verified under the app policy. Wipe on logout/account switch. Without safe caching show offline/unavailable, not an empty budget. Block writes when offline and explain why; no invisible write queue. Test airplane mode, recovery, cache corruption, interrupted replacement and process recreation.

## Required race tests

Slow read A → write → read B → late A; logout while native compute runs; same ID on a different server; poll during editor save; server commits but connection drops; acknowledged create followed by failed refresh; background/resume loop. Assert no duplicate postings, cross-session leaks or stale overwrite.
