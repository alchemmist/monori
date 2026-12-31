# Monori for Android

Start with the [Tauri Mobile preview](mobile/README.md) for the current Android direction. Its debug package is separate. The commands below refer to the preserved Compose client, not Tauri.

## Compose reference

Native Kotlin/Compose client for an existing Monori server. **Development build, not a release.** Debug APK packaging, Android JVM tests and host integration with the production transport and Rust library have been checked. Device validation is still required; [progress and parity](PROGRESS.md) separates those results.

## Clean checkout

Use macOS arm64 or Linux x86_64 with Bash, `unzip`, JDK 17 (`JAVA_HOME`), rustup and the Android command-line tools (`ANDROID_HOME`, `sdkmanager` on `PATH`). Review the SDK and NDK licenses interactively. Do not copy licenses from another machine. From the repository root:

```sh
export RUSTUP_TOOLCHAIN=1.100.0
rustup toolchain install 1.100.0 --profile minimal
rustup target add aarch64-linux-android x86_64-linux-android
sdkmanager 'platforms;android-36' 'build-tools;35.0.0' 'ndk;28.2.13676358' platform-tools
export PATH="$ANDROID_HOME/platform-tools:$PATH"
cargo test --locked --manifest-path android/native/Cargo.toml
cd android
./gradlew :app:assembleDebug :app:testDebugUnitTest :app:lintDebug
./verify-apk.sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Gradle 8.11.1 (distribution checksum in wrapper properties), AGP 8.10.1 and JDK 17 support compile/target 36. API 26 minimum provides civil date APIs and Android Keystore. The [catalog](gradle/libs.versions.toml) matches Kotlin and its Compose/serialization plugins at 2.1.21; Compose BOM 2025.05.01. No system Gradle, cargo-ndk or Node needed. [Native build](native/build.sh) uses NDK r28c Clang for arm64-v8a and x86_64, API 26, with 16 KiB ELF alignment. Both variants use optimized Rust with overflow checks. `./gradlew :app:assembleRelease` builds unsigned with shrinking. Check the actual APK with `./verify-apk.sh app/build/outputs/apk/release/app-release-unsigned.apk`; this checks symbols and ELF/ZIP alignment, not runtime lookup.

For an isolated run install `sdkmanager emulator 'system-images;android-36;default;arm64-v8a'` (use `x86_64` on Linux), then run `./emulator-test.sh`. It uses a fresh temporary AVD, checks its serial and name, installs the two APKs, runs instrumentation and discards the AVD. Alternatively run `./gradlew :app:connectedDebugAndroidTest` with only a **fresh disposable** emulator attached. Use an API 36 arm64 image on Apple Silicon or x86_64 on Linux. Also test API 26 and 16 KiB pages (`adb shell getconf PAGE_SIZE`), rotation, font scaling, TalkBack, offline resume, removal of an account on a second client and process recreation. Never run these tests against personal data. A missing SDK license blocks dependency resolution even for Android JVM tests. If the library is missing, verify `ANDROID_HOME`, matching Rust targets, APK ABI and the `Kernel` keep rule. No fallback calculator is installed.

## Connect and recover

Enter `https://your-host.example/prefix` or the same address ending in `/api`. Check the displayed destination before signing in. The app requires platform-trusted HTTPS and does not follow redirects. An emulator reaches the host through `10.0.2.2`; use a test reverse proxy with a trusted certificate and a matching host name. Direct HTTP, including a default local Uvicorn address, is not allowed in the app. OIDC uses the system browser and the server's existing web callback. See the setup below.

Add a group and category under Budget, then enter an expense and select that category. Ordinary uncategorized rows appear in Transactions but do **not** enter accepted balances. Transfers require different accounts in the same currency. Account balances are snapshot projections, not reconciliation certificates: the API omits hidden rows including hidden adjustments. Mixed currencies disable aggregate projections. Input uses exact minor units and the current [two-place registry](../docs/currencies.md); dates are civil dates.

- A single verified session owns the snapshot, editor revision and foreground change cursor. Refresh on resume or manually if notifications are unavailable. A write is followed by a full read; transaction creation checks the returned ID. On “outcome unknown” check the server before entering anything again. There is no replay queue.
- The password is not persisted. A versioned, atomic, AES-GCM encrypted file in `noBackupFilesDir` binds the bearer, verified user, canonical server, timestamp and typed snapshot. One Android Keystore key; logout removes both. A cold read-only preview requires successful decryption, matching subject, unexpired token and cache age under 24 hours. Offline JWT metadata only restricts the previously verified record. Server revocation cannot be learned offline. Identity is rechecked before online use after restore. A failed refresh retains the last revision as stale. Device storage and key invalidation are not device-verified.
- Statement input uses the system picker, UTF-8 only, max 2 MiB. Check the account, category, duplicate flag and predicted comment before confirming. The server may merge transfers during commit. An exported XLSX is **not encrypted by the app** and remains at the destination you choose after logout.
- Existing T-Bank connections with advertised manual periods support a scoped custom request. Review account and dates; a mismatched preview prevents confirmation. No bodyless connection-wide sync. Challenge handling and background recovery require the web client. Do not test with a real bank.

### Authentik / OpenID Connect

This build handles exactly `https://monori.alchemmist.xyz/oidc/callback`. To use another deployment, build with `-PmonoriCallbackHost=your-host.example` and configure the same HTTPS callback on the server and provider. No IdP configuration or mobile callback endpoint is added by the client.

1. Connect to `https://monori.alchemmist.xyz/`. On Android 12+, if prompted, use Open link settings → Open supported links → Add link → `monori.alchemmist.xyz`. Return to the app. In Firefox set Open links in apps to Always or Ask before opening.
2. Tap Sign in with SSO. Authenticate only in the system browser at the expected identity provider. Choose Monori for the callback if Android asks. The code is valid for one sign-in; do not copy it, the callback URL or a bearer token into chat or logs. If a browser completes the web login instead, enable opening links in apps and start again from Monori.
3. The app checks `/api/auth/oidc/status`, POSTs `/api/auth/oidc/start`, retains the signed transaction only in memory and launches just the authorization URL. It checks exact HTTPS redirect, S256, state, expiry, and single-use response before POSTing JSON `{transaction, state, code}` to `/api/auth/oidc/finish`. It verifies `/api/auth/me` before fetching data. Killing the process requires restarting sign-in. SSO-only policy never falls back to a password.

For production auto-verification, the server owner must publish `/.well-known/assetlinks.json` linking `io.monori.app` to the **release** signing certificate. Do not publish a developer debug key. Without verification the device owner must explicitly allow the link. AOSP WebView Shell is not a full browser: install an actual browser when testing SSO.

## Isolated verification without an SDK

From the repository root with JDK 17, Rust 1.100.0 and `uv` (Python 3.15 recommended):

```sh
UV_PROJECT_ENVIRONMENT="$PWD/android/.local/venv" uv sync --locked --group runtime --no-dev
cd android
./gradlew -p host test --rerun-tasks
bash integration.sh
MONORI_SCALE=10000 ./gradlew -p host test --rerun-tasks --tests '*ScaleTest'
```

The [host build](host/build.gradle.kts) compiles the same Kotlin core and loads a real host JNI library. Only [integration.sh](integration.sh) sets the disposable test port. It starts loopback Uvicorn in a clean environment with a temporary SQLite path and recurring enabled, no sync worker or schedules. The [live test](host/src/test/kotlin/LiveTest.kt) creates a random user and deterministic financial rows through REST, checks both clients and discards the DB on exit. Never set the test port to an existing service. For manual emulator testing start the same isolated command with a separate temporary directory, route HTTPS through your test proxy, register a new test user, compare the ledger in a second web session, then stop Uvicorn and remove only that temporary directory. Host tests do not exercise ART, Android network security, Compose rendering or Keystore.

## Contract inventory

Paths relative to `/api`. See [REST](../docs/api.md) and [runtime](../docs/wiki/runtime.md). Unknown additive fields are accepted; failed reads do not synthesize amounts. Common errors: 401 invalid credentials/session, 403 policy, 400 semantics, 404 missing, 409 conflict, 422 schema, 429 rate limit. See [client tests](app/src/test/java/io/monori/app/ClientTest.kt) and [session tests](host/src/test/kotlin/SessionTest.kt).

| Feature | Request → response | Evidence |
| --- | --- | --- |
| Sign-in | GET auth/oidc/status → policy; POST auth/register JSON; POST auth/token form → bearer; GET auth/me → user | Live, client |
| Reads | GET snapshot → full JSON + X-Monori-Cursor; GET changes?since → cursor/refresh | Live, session |
| Ledger | POST transactions → id; PATCH/DELETE transactions/{id} → ok; PUT splits → splits; refund suggestions → rows; PUT/DELETE refund → ok; GET transactions?hidden=true → pages; POST transactions/bulk → affected | Live except bulk |
| Accounts and planning | POST accounts/groups/categories → id; PATCH/DELETE and POST reorder → ok; PUT budgets → ok; POST budgets/bulk → set | Live creates, assignment and goal distribution; other controls unverified |
| Transfers | POST transfers → `transfer_id` in current router; DELETE transfers/{id} separates legs; DELETE with-legs → deleted | Live create, from-transaction, link, unlink and delete both legs; see [router](../server/app/routers/transfers.py) |
| Rules | GET/PUT rules → revisioned document; POST preview?pending=true → token and rows with `account_id`; POST apply → updated | Live |
| Recurring | GET recurring → rows; POST → id; PUT by ID → ok; POST process → rows, created IDs and pending reminders; DELETE reminder or schedule → ok; disabled → 409 | Live create/list/edit/process/dismiss/delete |
| Files | POST import/preview text in JSON → rows with `bank_category`; POST import/commit → inserted/skipped; GET export/xlsx → bytes | Live, not system picker |
| Connections | GET connections/available → capabilities; POST connections/{id}/sync/preview → scope; POST sync → status | Mock preview only |

| Projection | Existing adapter | Android batch | Parity |
| --- | --- | --- | --- |
| Accepted balances | web engine `kernel.ts` balances | MFK `calculate` balances utility | Live expense, transfer and native extreme/hidden case |
| Budget, overview, year | `kernel.ts` compile/project | [JNI](native/src/lib.rs) v1, normalized DTO, Session floor 0001-01, period range, optional decimal account ID, both cutoffs 9999-12-31, rules snapshot-4 | Native direct comparison, carry/deficit, February refund; live annual and scope |
| Split validation | transaction router | MFK split utility, signed parts | Live split |

There is no Android budgeting engine. The Rust workspace is nested, locked separately and depends on the existing `kernel/` crate by path. No root build target depends on this project.

### Goal planning

In Budget, select the starting month and enter 1–120 months under an active goal. Review the proposed amounts, including any later assignments that will be cleared, before confirming. The native adapter runs the MFK compact distribution preview against that goal and its assignment history. The client sends a single bulk request and checks the resulting assignments on refresh. The budget explanation uses MFK derivation B1 for available funds and B2 for category carry; no client-side recomputation of carry or funding percentages.

### Rule editing

Settings → Rules opens the revisioned server document. Conditions may be nested in all/any groups. Enter amounts in major units; the client converts them to unsigned minor-unit strings. The server alone matches transactions. Draft preview does not save rules or enable applying changes. To update transactions, save the rule, reopen Rules and preview the saved document. Select pending rows or explicitly choose all. Both paths send a token and explicit IDs. If the ledger or rules changed, obtain a fresh preview rather than retrying the previous request.

### Workbook migration

Settings → Import workbook accepts an XLSX document up to 8 MiB (Android client limit). The app sends it to the selected server for [preview](../docs/migration.md), retaining the same immutable bytes in memory for confirmation. No persistent file permission or local temporary copy is needed. Inspect counts, years, warnings and budget conflicts. Correct any row errors before retrying. Map every marker/currency pair to an active account of that currency, creating the account first if needed. Existing budget assignments are kept unless you explicitly choose overwrite. Card tails are not bound. Cancel before confirmation to leave the ledger unchanged. The server does not restore transaction comments and cannot recover precision already lost in spreadsheet numeric cells. Preview and commit use multipart POST `import/workbook/preview` and `import/workbook/commit`; the latter returns created, skipped and budget counts.

### Private transaction links

In Transactions select up to 10,000 rows, create a private link, then explicitly copy it. The system clipboard is outside the app; logout does not erase it. To open a link, sign in, choose Private transaction link and paste the URL. Android does not register a catch-all external URL handler for self-hosted domains. Only the current server and exact configured prefix are accepted. The app extracts the UUID or selection slug, never requests the pasted URL directly, and uses authenticated POST `transaction-links` or GET `transaction-links/{key}`. Results filter the visible ledger without bulk selection. Hidden and deleted rows are not shown. Show full ledger removes the filter. Active membership is re-resolved on refresh and discarded on logout.

### Monthly comparisons

Overview compares the selected month and five preceding months for the current account scope. Income and expense use a common bar scale; labels show exact amounts. An inactive month is distinct from a recorded zero. Mixed-currency datasets suppress aggregate charts. Tap a month here or in the annual comparison for transactions dated in that month. Refund-adjusted economic figures can differ from cash entries dated in the same period.

### Account reconciliation

Accounts → Reconcile shows the latest 50 server receipts (`GET accounts/{id}/reconciles`). Enter the **actual bank balance**, not a difference. Confirm the account, currency and amount. Archived accounts have read-only history. The server calculates the difference on `POST accounts/{id}/reconcile` and includes hidden adjustments that may be missing from the snapshot balance shown on Android. A match produces a receipt but no transaction. The app checks history again before posting and verifies the new receipt and any generated adjustment after refresh. There is no atomic precondition on the server: if verification fails, inspect history and the ledger before taking further action. Do not retry blindly.

### Statement routing

Review the destination of each statement row. Only active accounts with matching currency can be selected. After changing an account or returning to automatic categorization, choose Recheck duplicates and categories. The server evaluates the complete ordered batch via POST `import/duplicates`; a change can affect duplicate counts even on another row. Manual category choices, including explicit uncategorized, survive rechecks. Parse errors and incomplete assignments block commit. The receipt includes inserted, skipped, merged and suggested transfer counts. Closing the preview without confirmation does not write transactions.

### Finding transfers

Accounts → Find transfers opens a read-only candidate list (`GET transfers/suggestions?reviewAccounts=true`). Review both dates, descriptions, amounts and accounts. Entries initially recorded against the same account require a correction before linking. Confirmation includes both transaction IDs and destination accounts; the server checks original assignments and reviewed names. Not a transfer excludes that pair from future detection. Automatically pair clear matches is a separate, confirmed **whole-ledger write** via POST `transfers/detect`, not limited to visible suggestions. The receipt shows merged and suggested counts. Refresh before retrying an uncertain result.

### Account currencies and refresh status

New accounts use the configured server’s public GET `currencies` catalog in server order. Only picker-enabled entries with two minor decimal places are supported. A catalog failure blocks creation, not the existing ledger; retry in the form. Existing account currency is read-only. Adding a second currency requires confirmation because it disables combined projections, including with archived and tracking accounts. Settings shows the time of the last successful snapshot read and distinguishes listening for changes, manual refresh, updating and stale state. This is ledger refresh status, not bank sync progress.

If Firefox follows the redirect into the web page, the updated web client offers **Open Monori** for Android callbacks without a browser transaction. Deploying that web change is necessary for this fallback; an APK update alone cannot change an existing deployed page.
