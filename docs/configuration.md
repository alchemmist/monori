# Configuration

monori is configured entirely through environment variables. There is no config
file.

Announcement delivery, read status and dismissal are scoped to the signed-in recipient in the API. SQLite administrators with SQL console access are trusted database operators: they can inspect or modify all deliveries. The PostgreSQL console does not allow access to the announcement tables. Before a SQLite downgrade below 0040, back up the database and explicitly remove any announcements and deliveries. The migration refuses to discard published messages. To preserve active inboxes, roll forward on 0040 instead of starting a 0039 binary against the upgraded database. SQLite keeps its non-reusing user ID sequence on downgrade. If account IDs may already have been recycled before upgrading, rotate the instance signing secret to invalidate old sessions.

## Environment variables

| Variable | Default | Purpose |
| ---------- | --------- | --------- |
| `MONORI_DEMO_MODE` | stage policy | `rw` enables isolated writable demo sessions. Any other explicit value forces read-only (`ro` recommended on public deployments). Without an override, only Kosm PRs (`MONORI_FIXTURE_TARGET=kosm-pr`), the dedicated `monori_dev` database and configured Dev/Prestable OIDC callbacks enable writes. Dev and test Compose set `rw`. Request hosts never select permission. Each worker admits 64 writable sessions, lasting two hours or until restart. |
| `MONORI_DATABASE_URL` | *(unset)* | Nonempty selects PostgreSQL for application connections. Apply numbered migrations and grants separately. |
| `MONORI_SQLITE_JOURNAL_MODE` | `DELETE` | SQLite only; `WAL` is also supported. Checked at bootstrap. |
| `MONORI_APNS_ENABLED` | *(unset)* | `1` enables [APNs delivery](#apns-delivery) on the API with explicit provider settings. |
| `MONORI_RECURRING` | *(unset)* | `1` enables [recurring payment endpoints](api.md#recurring-payments), not a timer. |
| `MONORI_DB` | `server/data/monori.db` | Absolute path to the SQLite database file. Its parent directory is created on startup. In Docker this is set to `/app/data/monori.db`. |
| `MONORI_ENCRYPTION_KEY` | *(auto)* | A urlsafe base64 32-byte Fernet key used to encrypt stored bank credentials, cached sessions and APNs device tokens at rest. If unset, one is generated once and persisted owner-only as `.encryption_key` next to the database. Set it explicitly to manage the key yourself: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. |
| `MONORI_AUTH_SECRET` | *(auto)* | Secret used to sign in-app auth JWTs (issue #34). If unset, a random one is generated once and persisted owner-only as `.auth_secret` next to the database, so logins survive restarts. Set it explicitly to share a secret across replicas or rotate it (rotating invalidates existing tokens). |
| `MONORI_ADMIN_EMAILS` | *(unset)* | Comma-separated emails that get admin rights (the in-app Admin panel: instance analytics, user management and the SQL console). The flag is synced on every login, so this variable is the single source of truth — remove an email and the rights are revoked at the next login. |
| `MONORI_MANUAL_PERIODS` | *(unset)* | FNS accepts finite foreground periods by default. For other compatible connectors, set to `1` on a single API process and use worker protocol v2 when remote. No effect on bodyless sync. |
| `MONORI_SYNC_ARCHIVE` | *(unset)* | With `MONORI_MANUAL_PERIODS=1`, set to `1` on the API for explicit all-available requests on adapters declaring `archive_boundary`. Requires matching worker support. Neither real bank pilot qualifies. |
| `MONORI_SYNC_STREAMS` | *(unset)* | Set to `1` on the API with `MONORI_MANUAL_PERIODS=1` for replayable newest-first adapters declaring `stream_days`. Requires private worker protocol v3 when remote. No real bank currently advertises this capability. |
| `MONORI_SYNC_SCHEDULES` | *(unset)* | Set to `1` at API startup with `MONORI_MANUAL_PERIODS=1`, `MONORI_VERIFIED_REFRESH=1` and `MONORI_SYNC_BACKGROUND=1` to allow owner opt-in for session-only incremental schedules. FNS supports this; T-Bank and Yandex Pay do not. |
| `MONORI_SYNC_BACKGROUND` | *(unset)* | Set to `1` on the API with manual periods enabled to accept `?background=true` for manual starts, resumes and challenge answers. Up to four background calls per API process; does not enable schedules by itself. |
| `MONORI_SYNC_WINDOWS` | *(unset)* | Set to `1` on the API with `MONORI_MANUAL_PERIODS=1` to split explicit finite ranges on window-resumable range connectors. At most 32 deliveries across linked sources per split request. Neither real pilot currently advertises a window limit. |
| `MONORI_VERIFIED_REFRESH` | *(unset)* | Set to `1` on the API with `MONORI_MANUAL_PERIODS=1` to allow explicit `incremental` and `next_gap` requests. Does not enable scheduling or change bodyless sync. |
| `MONORI_SYNC_OVERLAP_DAYS` | `3` | Positive number of verified calendar days to revisit on incremental refresh, bounded by the initial verified horizon. |
| `MONORI_TBANK_RANGE_PILOT` | *(unset)* | Experimental T-Bank CSV date parameters. Requires `MONORI_MANUAL_PERIODS=1` on the API. Only for a consented, isolated pilot; see below. |
| `MONORI_YANDEX_HISTORY_PILOT` | *(unset)* | Experimental finite Yandex Pay and Split feed reader. Requires `MONORI_MANUAL_PERIODS=1` on the API. Only for a consented, isolated pilot. |
| `MONORI_CONNECTIONS_READ_ONLY` | `0` | Any value other than `0` hides the connector catalog, blocks non-GET connection routes (403) and prevents scheduling. Not a global database write lock. |
| `MONORI_SYNC_URL` | *(unset)* | Base URL of the standalone bank-sync service (e.g. `http://sync:8010` in the production compose). When set, the API delegates bank syncs there over the private network; when unset, syncs run in-process, which requires the `connectors` extra and a Playwright Chromium in the API image. |
| `API_PORT` | `8077` | Dev only — the port the local API runs on and the web dev server proxies to. Set via the `make` variable of the same name. |

The production back container sets `MONORI_DB=/app/data/monori.db` in
`deploy/Dockerfile.back`; in production the static frontend is served by the
front (nginx) container. Outside Docker the server also auto-detects a bundled
frontend at `server/static` (populated by `make build`).

## Workbook upload limits

Preview and commit share these API settings. Set positive integers in the
backend environment and restart the API. Zero does not disable a limit.

| Variable | Default | Scope |
| --- | --- | --- |
| `MONORI_WORKBOOK_MAX_FILE_BYTES` | `8388608` | Compressed `.xlsx` file (8 MiB) |
| `MONORI_WORKBOOK_MAX_ENTRIES` | `512` | All ZIP entries |
| `MONORI_WORKBOOK_MAX_UNCOMPRESSED_BYTES` | `33554432` | Sum of expanded ZIP entry sizes (32 MiB) |
| `MONORI_WORKBOOK_MAX_SHEETS` | `64` | Sheet declarations, including hidden sheets |
| `MONORI_WORKBOOK_MAX_ROWS` | `100000` | Total row spans across the workbook |
| `MONORI_WORKBOOK_MAX_CELLS` | `500000` | Total cell budget, including sparse grids and expanded ranges |
| `MONORI_WORKBOOK_CONCURRENCY` | `2` | Simultaneous reads and imports per API process, shared by preview and commit |

The cell limit covers the grids the importer iterates, not just saved values.
For example, even one cell at `AD20000` extends the grid to 20,000 rows by
30 columns: 600,000 cells, over the 500,000 default before other sheets count.
Remove unused rows and columns first. If the range is intentional, test a
representative copy with a higher `MONORI_WORKBOOK_MAX_CELLS` and check peak
memory at the configured concurrency before raising the production limit.

The API caps the entire multipart request at the file limit plus 1 MiB for
headers and form fields. Keep `client_max_body_size` for `/api/import/workbook/`
in `deploy/nginx.conf` in sync (default `9m`). For example, for 16 MiB files,
set `MONORI_WORKBOOK_MAX_FILE_BYTES=16777216`, change that directive to `17m`
and rebuild the front image or mount the updated config at
`/etc/nginx/http.d/default.conf`. Check any outer proxy as well. This does not
change limits for statement imports. Multipart spooling happens before a worker
slot is acquired. If the measured file size exceeds the limit, the API returns
`413` without taking a slot. The API also enforces the limit while reading.

## APNs delivery

Delivery is disabled by default. After migration 0050 and client rollout, set the following server variables:
`MONORI_APNS_ENABLED=1`, `MONORI_APNS_ENVIRONMENT` (`sandbox` or `production`),
`MONORI_APNS_TOPIC` (exact bundle ID), `MONORI_APNS_TEAM_ID`, `MONORI_APNS_KEY_ID`
(the two Apple identifiers, ten alphanumeric characters each), and
`MONORI_APNS_KEY_FILE` (path to a read-only, restricted `.p8` P-256 signing key).
Never commit keys or expose them to the client. Keep `MONORI_ENCRYPTION_KEY`
stable across workers. Restart after changes or key rotation. Invalid settings
disable registration and the consumer, not opt-out. Leave previews and copies off.

Each enabled API process starts one HTTP/2 worker. It signs ES256 JWTs in memory,
refreshes them every 40 minutes and connects only to Apple's matching endpoint.
New admin announcements target current inbox recipients. New reminder-only
occurrences target their owner when `POST /api/recurring/process` materializes
them with `MONORI_RECURRING=1`; there is no calendar timer or historical replay.
The worker checks for due jobs every five seconds when idle. New work coalesces
by device and event. Transport errors, 429 and 5xx get at most three attempts
(60 and 300 seconds between retries, five-second transport timeouts). Jobs expire
after an hour. Device-specific APNs rejections remove registrations. Permanent
provider errors drop the job; check credentials and topic without logging tokens
or headers. Crashes can duplicate delivery; revocation cannot recall in-flight
alerts. Test offline with `pytest -q server/tests/integration/test_push.py`.

## Deployed bank browser preview

Opt in by injecting the same dedicated Fernet key (`MONORI_BANK_PREVIEW_KEY`)
into the API and worker only, after both have been upgraded. Never reuse the
ledger encryption key or expose this value to the frontend. Require HTTPS at
the public ingress. The API advertises `browserPreview` to authenticated users.
The worker checks a short-lived encrypted connection ticket and encrypts the
image bound to that ticket. This does not secure other worker routes; keep the
worker private. The foreground Tab can request a screenshot before the first
challenge using its request UUID (a dedicated preview header for bodyless sync).
The API checks the active owner and resolves the server run ID for storage;
the request UUID cannot cancel a run. Browser startup and blocking navigation
can delay capture. Refresh requests take a new viewport rather than reading storage.
Deployed previews hide sensitive controls without colored overlays, but bank pages may
still show private data. Only request screenshots on a private display. Remove
the key from both services and restart to disable. Never enable local flags in
production.

For the private Socrat RustFS service, set `MONORI_PREVIEW_S3_ENDPOINT` to
`rustfs.rustfs.svc.cluster.local:9000` on the API only. Supply a separate
Fernet `MONORI_PREVIEW_STORAGE_KEY` and dedicated `MONORI_PREVIEW_S3_ACCESS`
and `MONORI_PREVIEW_S3_SECRET` with only `s3:PutObject` on
`monori-bank-previews/v1/*`. Provision the private bucket first, with versioning
off and an enabled one-day expiration rule on `v1/`. The API encrypts each image before returning it and queues only ciphertext.
One writer replaces the run's opaque object in submission order (eight outstanding
images maximum). A full queue or encryption failure rejects the preview, never
the sync. Display does not confirm storage: a later upload failure emits only
`bank_preview stage=upload_failed`, and an API crash can lose queued uploads.
Internal S3 uses signed HTTP on the restricted cluster network, never an Internet endpoint. No
read or public link is provided. Closing the tab clears the local view; server
expiration runs asynchronously after the lifecycle threshold. Without the S3
endpoint previews are transient. Local-only mode never writes to the bucket.

## Local bank browser preview

For isolated development only, bind Vite, the API and any separate worker to
`127.0.0.1`. Set `VITE_LOCAL_BANK_PREVIEW=1` for the Vite dev server and
`MONORI_LOCAL_PREVIEW_KEY` to a dedicated random secret on the API and worker
only. Do not expose this secret through Vite. Remote previews require a worker
URL on `http://127.0.0.1`. Leave both settings unset in production.

During a live sync, **Take screenshot** requests a single viewport image for
the signed-in owner. Click the thumbnail to zoom and press Escape to return.
The last successful screenshot remains zoomable even if a later request fails.
Cancel, stop the sync or close the tab to discard it.

Safety and limits:

- The browser serves requests while polling and waiting for answers. A blocking
  navigation may outlast the eight-second request. Retry rather than restarting sign-in.
- No file is written. Preview does not enable connector debug captures.
- Form controls are masked by default. Only for a private, loopback-only development
  session, set `MONORI_LOCAL_PREVIEW_UNMASKED=1` on the browser worker to show the
  original viewport. This can reveal credentials, codes and financial details.
  Keep it off in production. Do not share screenshots.

## The database file

Without a PostgreSQL URL the API uses SQLite with foreign keys enabled.
Do not share one SQLite file across running instances. Use the
[backup procedure](data-model.md#backups), not a live file copy. In WAL mode
committed writes may still be in the sidecar.

Even with PostgreSQL, automatically generated secrets live in the parent of
`MONORI_DB`, not in the database. Persist that directory or supply stable keys.

## API authentication

monori is multi-user: people register and sign in in the app, and private budget routes
require the resulting bearer JWT. MCP uses separate [personal tokens](mcp.md). Each user sees only their own
data. The docs site (`/docs`) and the OpenAPI endpoints (`/api-docs`,
`/api-redoc`, `/openapi.json`) are intentionally left public so the
documentation is always reachable. The former instance-wide `MONORI_API_TOKEN`
guard is retired. See [the API reference](api.md#authentication) for the auth
endpoints and scoping rules.

For optional OIDC configure `MONORI_OIDC_ISSUER`, `MONORI_OIDC_CLIENT_ID`,
`MONORI_OIDC_CLIENT_SECRET` and `MONORI_OIDC_REDIRECT_URI` on the API. Verify
linked identities before setting `MONORI_SSO_ONLY_USER_IDS`: only OIDC sessions
for the listed local IDs are then accepted. Empty denies all JWT sessions; unset to
restore optional SSO. Revoke existing [MCP tokens](mcp.md#disconnect) separately. See the repository README for provider setup.

## Bank sync connectors

Beyond manual statement upload, an account can be connected to a **bank
connector** that pulls transactions on demand ("Sync now" on the Accounts page).
Syncs run only when you trigger them unless both the operator and the account
owner enable an eligible schedule. See the [support matrix](sync-history.md#support-matrix)
for the distinction between importing rows and verifying an entire interval.

Enabling connectors takes two things:

1. **A stable encryption key.** Supply `MONORI_ENCRYPTION_KEY` or persist the
   generated file (see above). Restoring the database alone is insufficient.
2. **The connector's runtime.** The bundled T-Bank connector drives the real web
   cabinet with a headless browser, so it needs the optional `connectors` extra
   and a browser:

   ```bash
   uv sync --group test
   .venv/bin/playwright install chromium
   ```

T-Bank uses your phone and password. For each linked account, supply the
bank account number from its operations link in the cabinet, not a card
number or the full URL. Verify it before the first import. Enter any SMS
code only in Monori. The saved browser profile and quick-login code are
encrypted at rest. The bank may require confirmation again. Temporary
browser files and downloaded statements can contain plaintext during a run;
protect the worker host, temporary storage, backups and encryption key.

### T-Bank manual period pilot

The default sync is unchanged. For an explicitly authorized test in an isolated
instance, set `MONORI_TBANK_RANGE_PILOT=1` before starting the API and, if
separate, the sync worker. Keep browser debug captures and headed mode off.
Use a test database: [manual period requests](api.md#manual-period-pilot) can
write transactions even when the outcome is `partial`. Remove the pilot flag
and restart both services to disable the experiment.

Sign-in, blocked access, opening operations and downloading the CSV have separate
error messages. These identify the failing step, not the underlying cause. If
T-Bank blocks sign-in, check access in the bank app before retrying. For an
operations error, verify the linked account reference. A CSV timeout does not
establish a bank date limit. No raw bank page or account URL is shown.

The pilot assumes `Europe/Moscow` and inclusive millisecond parameters. It
requests one export for the linked account, without restricting direction,
and filters by **operation** date rather than payment date. A changed URL or
malformed CSV fails the pull. A matching URL does not establish that the bank
filtered the file, exported every operation, or honored the timezone. Even a
valid header with no rows is therefore `partial`, not verified empty. No
coverage, incremental baseline or all-history support is inferred.

Before enabling general use, compare the selected account and period in the
cabinet with the CSV for one day, a week, an older month and an empty interval.
Compare the counts and multiplicities for credits and debits with two adjacent
subranges. Record only sanitized conclusions, never URLs, files or screenshots.

### Yandex Pay

The Yandex Pay connector reads the Pay card history visible in the Yandex Pay
web interface. It has no per-account `bankRef`: every fetched operation is
written to the local account from which the connection was opened. Link one
local account to the connection. The available history range and operation
details are limited to what the web interface currently exposes. Its encrypted
browser profile is reused between syncs. Monori also saves an encrypted cookie
checkpoint before a recognized Pay SMS or PIN prompt. For a manually selected
four-digit format it checkpoints when the answer arrives. The checkpoint can
survive a failed import; SMS codes are not saved as session fields. A redirect to
the bank landing page without a visible login step can reopen history once.
Yandex may still require reauthentication. Leave the optional Yandex login
blank to select an account in Monori when Yandex offers multiple accounts.
Enter CAPTCHA answers, SMS codes and the separate Pay PIN only in the sync
dialog. **Remember PIN for future syncs** is optional. Only after reaching Pay
card history does Monori retain the PIN with the encrypted bank session. This
is recoverable by the server, not a password hash. A restored session can use
it once on a verified existing-PIN screen, not to create a PIN or handle SMS.
Disconnect the bank or replace credentials to remove the saved session and PIN.

If Yandex changes the page or removes the visible code field while an answer
is pending, Monori discards that answer and checks the current login step.
It does not replay the code. If an existing PIN entry screen stalls without an
alert or another blocker, Monori can check the history URL once in the same
session. This check cannot drive sign-in, send a code or submit the PIN again.
It skips PIN creation and confirmation. When creating a PIN, Monori can confirm
the new PIN once if Pay explicitly requests repetition, even if the original
heading remains. If the field clears without an identifiable repeat prompt,
Monori offers one manual confirmation after three seconds. Check the screenshot
and cancel unless Pay actually requests confirmation. History requires the active
Pay card filter for Yandex Pay or the Split filter for Split before importing
any rows. Split has its own connection and reads only `/my/history`. Both
providers use the same period and browser preview settings.

#### Manual period pilot

Only with explicit consent and an isolated database, set
`MONORI_YANDEX_HISTORY_PILOT=1` on the API and worker before startup. Use
headless mode without debug captures and link exactly one account. The pilot
is separate from bodyless sync. Remove the flag and restart to disable it.

The reader checks the selected account filter before and after each view. It reads
before scrolling, skips rows newer than the request and follows the lower day
until a strictly older date appears. It uses matching links only to correlate
adjacent views in memory, not as persistent transaction IDs.
Day and month labels without a year use the current Moscow year automatically.
Explicit years and matching machine dates take precedence. Future dates and
ascending dates stop the read rather than implying a rollover. Unclear headings,
ambiguous overlaps, a stall or a safety budget stop the read. The trailing
unclosed day is withheld. A card filter or login loss fails the pull.

All pilot results are `partial`, including a blank list. In-range rows can be
imported; no verified coverage or all-history claim is made. The timezone
(`Europe/Moscow`), newest-first order, link stability, date controls, year
labels and empty/end markers still need verification on a real account.

### Browser connector safety

This is automated access to your own account and is a grey area under the bank's
terms of service — use it on your own account at your own risk. Keep the
instance off the open internet and restrict access to the private worker.
Leave `MONORI_CONNECTOR_DEBUG` and `MONORI_CONNECTOR_HEADED` unset for real
accounts. The standalone Compose worker defaults to no raw captures. Changing
this setting does not remove existing files in `sync-debug/`; review and
remove old captures separately. Debug captures can contain financial data and secrets. Never attach
them to reports. See the [live verification checklist](connector-guide.md#live-verification-checklist).

### Scheduled refresh

Deploy the matching worker, schema, API and web client before enabling the
four schedule flags listed above. Use one API process when legacy sync is
available. Restart the API. For eligible bank adapters verify a finite statement
through today for every linked source before owner opt-in. Neither T-Bank nor
Yandex Pay qualifies. [FNS receipts](importing.md#fns-receipts-my-receipts-online)
instead require a connected, idle login with a saved session, not a linked-account
baseline. See the [schedule API](api.md#scheduled-incremental-refresh-offline-pilot).

To stop polling, unset `MONORI_SYNC_SCHEDULES` and restart the API. This does
not revoke consent or undo a running import. Keep polling off after a restore
until owners review saved schedules. Remove unwanted schedules before restart;
otherwise an overdue slot can run when polling resumes.

### Diagnosing browser sync

A second sync cannot take over an active login. Collapse the original tab
instead of closing it. Wait for the first request to finish before retrying.
The activity strip is indeterminate, not a percentage of transactions fetched.

The worker emits `bank_sync` events with a random `trace_id` for each browser
launch, bank, stage and elapsed milliseconds (including user wait). Search
for `stage=failed` and follow that ID backwards. `restore` means cookies were
supplied to Chromium, not that the bank accepted them. `login_exhausted` means
the bounded polling loop ended; `browser_error` is a browser operation failure;
`history_lost` means the history document disappeared. `finished` covers the
browser only, not the database commit or proof of coverage. A duplicate request
can produce `stage=connection_busy` on the API without launching a browser.

After a four-digit Pay answer, `pay_typed` confirms keyboard input, not
acceptance by the bank. Three consecutive idle polls at the same bank URL
can trigger one `pay_reopen` of the fixed history page. A visible input,
frame, dialog, busy indicator or alert blocks this recovery. `pay_offsite`
means the browser is outside the bank origin. No answer is replayed.

For T-Bank, `navigation_interrupted` and `connection_reset` during the initial
home navigation can trigger one `entry_retry` before any credential entry.
An existing sign-in redirect takes precedence. `dns_failure`, `tls_failure`
and unclassified `entry_failed` do not trigger this retry. No raw network
error or URL is included in these events.

Trace export is off by default. On the worker only, configure
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` with the trusted HTTPS OTLP/HTTP traces
URL and set the matching `OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE`,
`OTEL_EXPORTER_OTLP_TRACES_CLIENT_CERTIFICATE` and
`OTEL_EXPORTER_OTLP_TRACES_CLIENT_KEY` file paths for mTLS. The batched
`monori-sync` / `bank.sync` span carries only the bank, stage events and status.
Never attach page content, account references, dates, challenges or credentials.
Do not enable browser debug captures to diagnose production failures.

For local Yandex Pay period testing, `MONORI_YANDEX_TRANSACTIONS_PAGE=1`
on the browser worker tries the transactions history after login. It requires
an active Pay card button and a single wallet source filter. If the controls
or supported operation links are missing, it tries the original history page
before reading rows. Both readers scroll the nearest scrollable ancestor of
the last operation, falling back to the document. A stall remains partial.

### Isolated T-Bank browser trust (opt-in)

For workers that cannot validate T-Bank's Russian Trusted Root CA chain, install
Playwright Firefox (`playwright install firefox`; Linux images also need its
runtime dependencies), OpenSSL, curl and NSS certutil. Run
`sh scripts/prepare-tbank-trust.sh /private/new-directory` once in a trusted
provisioning environment. The script checks the DER SHA-256 pin before importing
one root for TLS server certificates. Independently review the fingerprint before
deployment. Mount only the resulting `cert9.db` read-only and set the worker's
`MONORI_TBANK_FIREFOX_CERT_DB` to its absolute path. Treat this file as trusted
configuration. The root applies to **all sites in that T-Bank browser**, not just
one hostname. No OS trust changes or HTTPS exceptions are needed. Firefox uses a
separate session profile and may require fresh sign-in. Unset the variable to
return to Chromium. The sync image includes Firefox but does not enable it or
install any additional trusted roots by default.

## Existing installations and unowned data

Registration creates a new Cash account. It does not assign legacy accounts,
category groups or bank connections with no owner to the first registrant.
Before an upgrade, stop writes, back up the database and verify the backup on
an isolated instance. Inventory unowned rows and budget years outside 1000–9999.
Verify the intended owner and periods against original records. Have the database
operator review and apply explicit mappings in a transaction on the copy first.
Compare account balances, transaction counts, assignments and connection ownership
before repeating on the installation. Roll back discrepancies. Do not assign all
unowned records to a user based on registration order, truncate years or bulk
delete apparently identical purchases.

For a budget year typo, use the following template on the isolated copy. Replace
all three example values with the verified category, recorded year and correct
year. Inspect **all** months in both years first. If any target month conflicts,
stop and reconcile the amounts individually. The primary key prevents overwriting
an existing cell. The example rolls back; only commit an operator-approved mapping
after validating the returned rows and totals against the source records.

```sql
BEGIN;
SELECT category_id, year, month, amount FROM budgets
WHERE category_id = 123 AND year IN (20260, 2026);
UPDATE budgets SET year = 2026
WHERE category_id = 123 AND year = 20260
RETURNING category_id, year, month, amount;
ROLLBACK;
```
