# iOS release rehearsal and TestFlight handoff

The repository builds **unsigned** archives only. No signing identity, Apple account, device, provisioning profile or upload is needed. A successful dry run is not evidence of device behavior, Apple validation or approval. Do not distribute these artifacts.

## Reproduce an archive

Use an exclusive, clean checkout on Apple Silicon without Apple credentials. Reference tools: full Xcode 27.3 with iOS SDK and Simulator, Swift 6, XcodeGen 2.49.1, CocoaPods 1.17, libimobiledevice, ImageMagick 7, Python 3.11+, Node 24, npm, Rust 1.100.0 with rustfmt and wasm-bindgen-cli 0.2.131 matching the root lock. Confirm `xcode-select -p` points to Xcode, not Command Line Tools. From the repository root:

```sh
rustup target add wasm32-unknown-unknown aarch64-apple-ios aarch64-apple-ios-sim
make ios-check
# Choose ONE per clean checkout (both include ios-check):
make ios-simulator
# OR
make ios-release-dry-run IOS_BUILD_NUMBER=42
```

[Make](../../Makefile) runs Swift and metadata tests, builds the shared MFK WASM with locked Cargo dependencies and installs both npm lockfiles. The [builder](../../scripts/ios/build.sh) initializes the ignored `mobile/src-tauri/gen/apple` project, replaces Tauri's icons with opaque Monori icons, adds the privacy resource and regenerates the Xcode project. The pinned Tauri CLI builds the Safari frontend in `dist-ios` and merges [Info.ios.plist](../src-tauri/Info.ios.plist). Both variants use `--no-sign --archive-only`. Keep the `MonoriBridge` macOS host minimum aligned with `MonoriIOS` (14.0). Xcode 26 checks that dependency during iOS cross-compilation; the app deployment target remains iOS 16. The builder fetches the complete locked Cargo dependency graph before switching offline. A target-only fetch can omit macOS host dependencies such as `embed_plist` on fresh runners. Never regenerate Android or run two builds in the same tree. If `gen/apple` exists, preserve any work and move it outside the checkout before retrying. Do not commit generated files. Reproducibility means repeatable inputs and checks, not identical Xcode bytes.

- Simulator: arm64 Debug, `io.monori.app.debug`. See [Simulator smoke test](Simulator.md). Never submit it.
- Device: arm64 Release, `io.monori.app`, iOS 16+. Marketing version comes from `tauri.conf.json` and must match the mobile Cargo package. `IOS_BUILD_NUMBER` overrides the rehearsal default `1` for **both** init and build; use a canonical integer 1–9999. No GitHub release or Android version code selects it.
- Output: `mobile/src-tauri/gen/apple/build/app_iOS.xcarchive`, app under `Products/Applications/Monori.app`. The [validator](../../scripts/ios/release.py) checks target, version, ID, absence of provisioning/signing metadata, variant-specific APNs and associated-domain entitlements, default transport security, Face ID purpose, bundled privacy declarations and current MFK/demo asset names in the executable. Recheck a device build before changing any inputs with `IOS_BUILD_NUMBER=42 python3 scripts/ios/release.py release --verify`. Investigate mismatches; do not edit the archive to pass.

## Owner-only gates before TestFlight

1. Record approved commit, tool versions, marketing version, next unused increasing build number and test results. Confirm the organization owns the explicit `io.monori.app` App ID and matching App Store Connect record. Confirm supported Xcode/SDK, current agreements, distribution roles and provisioning. Never use a personal team or check credentials, profiles, certificates or archives into source control.
2. Review [PrivacyInfo.xcprivacy](../src-tauri/PrivacyInfo.xcprivacy) and Xcode's aggregated privacy report against the exact dependencies and supported servers. The manifest assumes connected users send account identifiers, email, financial and purchase records and user content for app functionality, without tracking. Check retention, linked data, diagnostics and third parties against App Privacy answers and the published policy. Review device tokens and app-only preferences (`CA92.1`). Reconfirm app-container file metadata (`C617.1`) and elapsed time (`35F9.1`) reasons. Reassess on SDK or storage changes. Face ID is local system authentication, not biometric collection. Default app-only Keychain access requires no sharing entitlement. Do not relax ATS. Obtain export-compliance review; do not assume an encryption exemption.
3. After separate authorization, the release owner must create a **new signed Release archive** on a trusted signing Mac from the verified revision and identical device metadata and resources. Use the organization's distribution setup and App Store Connect distribution, not ad hoc or development export. Preserve the build number; inspect final bundle, entitlements, privacy report, signer, profile, icons and symbols in Xcode Organizer. Validate before uploading. Keep symbols and release evidence privately. Nothing in these Make targets signs or uploads.
4. After processing, verify the displayed version and build in TestFlight, resolve compliance prompts, supply beta notes, contact and synthetic review access. Start with internal testers on dedicated devices. Check clean install and upgrade, offline demo, test HTTPS login, Face ID allow/deny and enrollment changes, background/lock, logout, failed requests and recovery. Confirm no secrets in logs or app snapshots. Block external testing until physical checks pass and Beta App Review requirements are met.
5. For a bad build, stop rollout, expire it in TestFlight, investigate and repeat with a higher build number. Never overwrite an existing build or assume a downgrade preserves sessions. Escalate suspected exposure for revocation and credential rotation through the owner.

## Device prerequisites

1. Register Push Notifications and Associated Domains on both App IDs and regenerate the intended profiles. Use a test device, not personal data. After owner approval only, pair it in Xcode, enable Developer Mode if needed and select the authorized development team and profile. Run a signed development build with the debug identifier. Check the effective `aps-environment` against the server environment and topic. An unsigned device archive is not install evidence.
2. For HTTPS browser callbacks, the owner of `monori.alchemmist.xyz` must publish a valid Apple app site association file under `/.well-known/apple-app-site-association` authorizing the corresponding application identifiers in `webcredentials`. Do not guess the Team ID. Check [ASWebAuthenticationSession](https://developer.apple.com/documentation/authenticationservices/aswebauthenticationsession) and exercise cancellation and a complete sign-in before enabling distribution.
3. Set up [APNs configuration](../../docs/configuration.md) only on an authorized test backend. Store the provider key outside the repo. Use development APNs for debug and production APNs for TestFlight; match the exact bundle ID. No signing or APNs secrets belong in the PR workflow. Verify opt-in, background delivery, tap, token replacement, account isolation, opt-out and logout. A simulated alert is not APNs evidence.
4. Exercise biometric enrollment, cancellation, lockout, background, cold start, network loss and expense reconciliation. Collect sanitized device performance and crash evidence. Review [App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/) including account deletion and login options, [App Privacy](https://developer.apple.com/app-store/app-privacy-details/) and [TestFlight](https://developer.apple.com/testflight/) before any upload. No compliance determination is implied.

## Write recovery checks

Use a disposable ledger. If Quick receives a timeout, HTTP 429 or an incomplete success reply, verify that it refreshes the ledger without resubmitting. Check the ledger before entering the transaction again. The native gateway rejects repeated write UUIDs and stops accepting new writes after 65,536 keys in one session. Sign out and sign in again to start a new session; never evict a key to force a retry.
