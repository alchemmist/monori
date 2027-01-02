# Android release and updater contract

## Delivery boundary

Release `v0.0.11` contained only `CHANGELOG.md`; it is not an Android upgrade baseline. Do not equate GitHub's latest tag with Android availability. The scheduler and authorized manual dispatches use the same generated [Release workflow](../../docs/quality-graph-migration.md#production-release) for admission, full Quality Graph, image publication and mandatory Dev E2E. [Downstream](../../.github/workflows/release-downstream.yml) holds the production write lock, verifies promotion, then [publish.py](../../scripts/release/publish.py) computes the stable tag, summarizes changes with fallback and attaches `CHANGELOG.md`. Do not edit the generated workflow to enable Android.

Only `ANDROID_RELEASE=enabled` (repository variable) adds installation notes and exports a version after successful release creation. A no-op, failure or disabled flag exports nothing. Hotfix and rollback do not publish Android assets. Android uses that exact promoted commit and version, **not** the current branch tip. This intentionally extends a published mutable release rather than converting production delivery to drafts. Do not enable immutable releases without redesigning this handoff.

[Verification](../../.github/workflows/android.yml) has read-only permissions. Relevant PRs run mobile checks, ARM64 debug build, lint and Gradle unit-test task (currently no Kotlin tests). Manual dispatch adds test signing, simulated uploads and a fresh x86_64 emulator; it cannot publish. Before shared migration the downstream call builds the planned version, requires the emulator to confirm that version, and passes only the unsigned ARM64 APK by artifact ID and SHA-256. The release step recomputes the stable version and rejects drift. Only a successful post-promotion release creation permits signing that artifact. Shared web typing, broader frontend tests and kernel coverage stay in Quality Graph. No privileged PR triggers or shared build caches. APK compilation retries Gradle HTTP 429/502/503/504 responses at most twice with increasing delay and jitter. Signing, uploads and installation are outside that retry loop. A failed Android job fails the run but never reverts a promoted server.

[Signing](../../.github/workflows/android-publish.yml) requires the protected main release caller. A separate hosted runner validates the transfer, signs without running npm, Cargo or Gradle and checks the final package. [Publication](../../scripts/android/publish.py) requires a stable release and matching tag commit. Upload order: `Monori-V-arm64-v8a.apk`, `android-SHA256SUMS`, `android-latest.json.sig`, then `android-latest.json`. Each file must download anonymously over HTTPS and match before advancing. The JSON is the commit marker: earlier files can be visible but are not an update. Identical assets are verified and reused; conflicts, downgrades or incomplete committed sets stop without deletion. Never clobber, retag or rerun a production train for recovery. Investigate failures and ship a higher normal version. If final readback fails, check all four public bytes before assuming publication failed.

`android-confirm` requires both reusable jobs to succeed and the signer to return the requested version **after** public readback. A skipped build, skipped signer or missing confirmation fails an opted-in handoff. This does not roll back production or authorize repeating migration. Disabled and no-op releases request no Android version.

## Build and verification

Use an exclusive clean checkout and a recent WebView (Chromium 120+). CI reference: Ubuntu 24.04, Node 26.13.1, npm 11.6.2, Python 3.12+, Rust 1.100.0, JDK 17, OpenSSL 3+, SDK platform 36, build-tools 36.0.0, NDK 28.2.13676358, Gradle 9.9.2 (wrapper checksum), AGP 9.5.2, Kotlin 2.2.10, Tauri CLI 2.13.1. Install Android command-line tools, review licenses yourself, set `JAVA_HOME`, `ANDROID_HOME` and use the SDK manager:

```sh
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/build-tools/36.0.0:$PATH"
export NDK_HOME="$ANDROID_HOME/ndk/28.2.13676358"
sdkmanager 'platforms;android-36' 'build-tools;36.0.0' 'ndk;28.2.13676358' platform-tools emulator
export ABI=arm64-v8a # Apple Silicon; use x86_64 on Linux KVM for smoke only
sdkmanager "system-images;android-36;default;$ABI"
export RUSTUP_TOOLCHAIN=1.100.0
rustup toolchain install 1.100.0 --profile minimal --component rustfmt,clippy --target wasm32-unknown-unknown,aarch64-linux-android,x86_64-linux-android
cargo install wasm-bindgen-cli --version 0.2.131 --locked
make android-test
make android-check
ABI=arm64-v8a make android-debug
ABI=arm64-v8a make android-release-dry-run VERSION=0.0.11
make android-smoke VERSION=0.0.11
```

Hosted Linux jobs use the checksum-pinned `scripts/install-wasm-bindgen.sh`
for the same CLI instead of compiling it. Update both architecture digests
with the WASM lock. Each job installs only its own Android Rust target plus WASM.

Use separate clean trees for different ABIs: generated JNI links are shared between variants. The wrapper, project, Kotlin bridge, resources, npm and Cargo locks are source. Never reinitialize `gen/android`. Wry sources, Tauri settings, Gradle properties for the version, compiled WASM, Vite output and native binaries are generated. Refresh `web/package-lock.json` with the web package when dependencies change. Android uses the CLI matching root Cargo.lock, not the older Linux bootstrap helper. Build scripts temporarily stamp mobile Cargo and Tauri files and restore them on exit. Never run two builds in the same tree. No byte-for-byte reproducibility claim.

The printed temporary directory contains `unsigned.apk` and **test only** results in `test/` including a public PEM. Remove the directory after inspection. Private keys are discarded automatically. `make android-smoke` creates a disposable AOSP AVD on port 5578 and refuses another device. It uses two versions of the same source, an unrelated test key and a synthetic native address preference seeded via emulator root, not demo persistence. It checks startup, in-place upgrade, rejected replacement and downgrade, dashboard, accounts, entry and Back. ARM64 is the only supported distribution ABI. A universal filename for a single ABI would mislead users; x86_64 is for emulation only. The Gradle directory name `universal` is not evidence of ABI coverage.

If the emulator times out while looking for Dashboard, distinguish a missing label from a hung `uiautomator dump`. The disposable emulator requests reduced motion. The smoke harness uses compressed accessibility trees, limits each snapshot process on the device and retries only incomplete reads, at most three times. It must observe a complete current hierarchy before tapping. Exhaustion fails verification; it is not evidence that the dashboard opened. The upgrade test uses `adb install -r`, not the live in-app network and system installer flow.

## App Links and recovery

The production [Digital Asset Links statement](../../web/public/.well-known/assetlinks.json) grants HTTPS link handling only to `io.monori.app` with its public release certificate. Before advertising browser login, verify an anonymous HTTPS 200 response at `/.well-known/assetlinks.json` with JSON content, no redirect, and the same SHA-256 as `ANDROID_CERT_SHA256` after removing colons and lowercasing. HTML means SPA fallback, not verification. On Android 12+ run `adb shell pm verify-app-links --re-verify io.monori.app` followed by `adb shell pm get-app-links io.monori.app` on a test device. Never add a debug signer to production.

Keep encrypted backups on independent media with the recovery password separately protected. Restore into an isolated encrypted volume with restrictive permissions. Verify the PKCS#12 alias `monori` using Java keytool, compare the DER certificate SHA-256 to a trusted installed release, and verify an Ed25519 test signature with the existing public key. Restore only matched keys to the protected environment. Keep the archive and password outside Git, build artifacts and logs. A second directory on the same disk is not disaster recovery.

## First production release: owner only

1. Review the workflow, source and dependencies. Run **Android verification** on main manually without secrets. Confirm KVM, SDK, signing and both jobs pass. Verify the app ID, icon, HTTPS callback host and App Links association. No change to a user's phone is required.
2. With explicit owner approval, on a trusted offline machine **outside any checkout**, use an encrypted volume, `umask 077`, a random password from a password manager and interactive prompts. Use one PKCS12 password for key and store. Do not use these commands for routine builds:

    ```sh
    keytool -genkeypair -storetype PKCS12 -keystore monori.p12 -alias monori -keyalg RSA -keysize 4096 -validity 15000
    keytool -exportcert -keystore monori.p12 -alias monori -file certificate.der
    openssl dgst -sha256 certificate.der
    openssl genpkey -algorithm Ed25519 -out update-private.pem
    openssl pkey -in update-private.pem -pubout -out update-public.pem
    ```

3. Record the certificate fingerprint and independently authenticate the metadata public key. Back up the store and both key pairs encrypted in two independent offline locations under controlled access. Store the password separately. Test restore on a clean offline machine, re-export the public material and compare against trusted copies. Never put keys in project files, runner caches, issue reports or logs.
4. Protect main, release tags and changes to workflows/scripts. Create `android-production` restricted to main; disable administrator bypass. For unattended publishing, enforce the main-only branch policy and protected caller without an environment reviewer. A mandatory reviewer pauses signing until approved. Only this environment receives the following, **not** repository secrets or workflow call inputs. From a secure provisioning terminal with the authenticated GitHub CLI, transfer the secrets without echoing them:

    ```sh
    export GH_REPO=alchemmist/monori
    openssl base64 -A -in monori.p12 | gh secret set ANDROID_KEYSTORE_BASE64 --env android-production
    gh secret set ANDROID_STORE_PASSWORD --env android-production
    gh secret set ANDROID_UPDATE_KEY --env android-production < update-private.pem
    ```

    Set environment variables `ANDROID_CERT_SHA256` (64 lowercase hexadecimal digits, no separators) and `ANDROID_UPDATE_PUBLIC` (complete Ed25519 SPKI PEM). Independently verify that public key, then set the **repository variable** `ANDROID_BUILD_UPDATE_PUBLIC` to the same public PEM (`gh variable set ANDROID_BUILD_UPDATE_PUBLIC < update-public.pem`). The unprivileged release build converts this SPKI to the raw Gradle pin. The protected signer checks for its own public pin in the transferred APK DEX before signing. This detects configuration drift, not malicious code; review the source and verify actual update behavior on device. Never put the private PEM in either variable. For a local unsigned production configuration, export `ORG_GRADLE_PROJECT_monoriUpdateKey` from `python3 scripts/android/pin.py < update-public.pem` before building. No private material belongs in the client. Keep release assets mutable for append, downloads public, and allow Actions contents write only for publishing jobs.

5. Only after the rehearsal and protections, set repository variable `ANDROID_RELEASE=enabled`. Use the next authorized **normal** Monori release. Approve the exact signing revision if required. Verify anonymous downloads, the signed report, installation and later a same-key upgrade on dedicated devices. Never upload local test artifacts.

Missing keys, fingerprint mismatch or signature errors: stop, check environment scope, PEM newlines, alias and base64 encoding, then restore from verified backups. Never substitute a debug key. For compromise, disable the flag, revoke access, inform users and investigate before further signing. Loss of the APK key generally prevents in-place updates; Android signing lineage requires advance planning, old-key access and platform support. Do not silently rotate. For metadata rotation distribute an app with independently trusted overlapping pins first; retire the old pin after migration. Compromised trust may require an independently authenticated manual APK upgrade. For a bad release ship fixed code with a higher version, not a downgrade. Debug package `io.monori.app.debug` remains separate. Development or Compose installs under `io.monori.app` with a different signature cannot upgrade in place; verify server sync and backup before any user-approved migration. Do not uninstall personal apps or assume sessions transfer.

## Updater protocol v1

Discover with `GET https://api.github.com/repos/alchemmist/monori/releases?per_page=100` (anonymous, descriptive User-Agent). Follow GitHub pagination, cache with ETags, honor rate-limit reset/Retry-After and back off on 403/429. Skip drafts, prereleases and releases lacking the pair. Do not treat network errors as proof of freshness. Select the greatest verified compatible code. Use only `https://github.com/alchemmist/monori/releases/download/vV/` plus the exact asset names. Restrict redirects to GitHub's HTTPS release asset hosts. No token, latest shortcut or custom backend.

[contract.py](../../scripts/android/contract.py) defines the report: UTF-8 compact JSON, sorted keys, one trailing LF, no BOM. `.sig` is exactly 64 raw Ed25519 bytes over the unchanged JSON, **not** base64 or a signature over the hash. Pin the public key in the application; raw key consumers use the 32-byte Ed25519 public key decoded from SPKI. Verify before parsing (16 KiB limit), reject duplicate fields, unknown schema, incorrect types, package, tag, stable channel or incompatible SDK. Never obtain a trust anchor solely from a manifest. Treat `releaseNotes` as text, `releaseUrl` as the tag page, not trusted HTML.

`schemaVersion=1`, `applicationId=io.monori.app`, `channel=stable`, `version=V` without v, `versionCode=1000000 + major*1000000 + minor*1000 + patch`. Accept only canonical ASCII components 0–99, 0–999, 0–999 respectively; no leading zeros, prereleases or build suffixes. The offset clears observed development codes 2, 3002 and 3004. Mapping is ordered, injective and below 2,100,000,000. Reject codes at or below installed and below the highest authenticated compatible offer already seen. A signature alone cannot guarantee freshness against withheld releases.

Match `minSdk` (26), `targetSdk` (36), `assets[].abi` against device ABIs. Require exact `filename`, tag-bound `url`, `size` (bytes, below 100 MiB) and lowercase `sha256` of the final signed APK. Stream with size limits. Before installation verify APK signing, independently pinned `certificateSha256` and current signer, package, name, code, SDK and ABI. Reject discrepancies and discard partial files. Reference checks from the repository root with trusted values and downloaded assets in `$DIR`:

```sh
openssl pkeyutl -verify -pubin -inkey "$PUBLIC_PEM" -rawin -in "$DIR/android-latest.json" -sigfile "$DIR/android-latest.json.sig"
python3 scripts/android/contract.py verify "$DIR" "$VERSION" "$CERT_SHA256" "$PUBLIC_PEM" "$INSTALLED_CODE"
apksigner verify --print-certs "$DIR/Monori-$VERSION-arm64-v8a.apk"
```
