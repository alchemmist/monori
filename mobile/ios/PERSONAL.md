# Free iPhone installation

## Safari (recommended for hosted SSO)

Visit the HTTPS Monori server in Safari, use Share → Add to Home Screen and enable Open as Web App where offered. Launch the icon and sign in normally. No IPA, Apple membership, provisioning or computer is required. The server must serve the [web manifest](../../web/public/manifest.webmanifest) and icons, not the SPA fallback. The web client retains its existing authentication model, not the native Keychain bridge.

Only standalone launches register the [offline worker](../../web/public/offline.js). After initial activation a network failure on an exact root navigation can show a static Retry page. There is no offline ledger, cached financial data, background queue or replay of writes. API calls, deep links, callback queries and non-GET traffic bypass the handler. Reconnect before using live accounts. Verify this with a disposable browser profile; do not clear a user's storage for troubleshooting.

## Personal signing (experimental, not TestFlight)

A file named `Monori-<version>-ios-unsigned.ipa` is a package for **local signing**, not an installable App Store build. Use a compatible iPhone with iOS 16 or newer. Check current iOS, account and regional restrictions before relying on any third-party tool. Only use your own Apple account and permitted devices. Never supply Apple credentials to Monori, GitHub Actions or a release maintainer.

1. When a release includes both files, download the IPA and `ios-SHA256SUMS` from that same release. On a Mac run `shasum -a 256 -c ios-SHA256SUMS` in their directory before importing the archive. Checksums cover the original bytes, not the re-signed app.
2. Follow the current [SideStore setup](https://sidestore.io/) on your own computer and phone, including any required pairing, Developer Mode and refresh configuration. Keep pairing records private. In SideStore use My Apps → + to select the verified IPA for personal signing. An alternative for developers is a local Xcode Personal Team build from source.
3. Refresh before the personal provisioning expires (typically seven days). Refresh is not guaranteed. Keep the same account and effective bundle identifier for upgrades; reinstalling or changing them may invalidate local Keychain access. Do not rely on unsynced data surviving an uninstall.
4. Check the installed version, restart, sign-in, background lock, logout and refresh on an isolated test account before trusting this route. Device installation and refresh have not been independently confirmed. Never install an IPA from an unknown signer.

Personal builds request neither APNs nor Associated Domains. They hide push enrollment and browser SSO. A server requiring SSO remains SSO-only: use Safari, not a password workaround. Biometric enrollment depends on the actual device and the entitlements granted by the personal profile. A provisioning error is not permission to change server policy or disable TLS.

## Rehearsal

Use the [device toolchain](RELEASE.md) and a clean checkout. Set `VERSION` to the intended stable version and `IOS_BUILD_NUMBER` to an integer from 1 to 9999. The stamping step changes local metadata: run in a disposable worktree only.

```sh
export VERSION=0.0.12 IOS_BUILD_NUMBER=15
(cd mobile && python3 ../scripts/android/version.py "$VERSION")
make ios-check
bash scripts/ios/build.sh personal
python3 scripts/ios/package.py /tmp/monori-personal
(cd /tmp/monori-personal && shasum -a 256 -c ios-SHA256SUMS)
```

The [read-only workflow](../../.github/workflows/ios-personal.yml) uses the caller run number, exports an immutable artifact ID and IPA digest, and never signs or publishes. A manual rehearsal is not a release. With `IOS_VERIFY_RELEASE=enabled` the protected train consumes this same artifact only after successful verification and promotion. The [publisher](../../.github/workflows/ios-publish.yml) checks the tag and original digest and verifies anonymous downloads of the IPA and `ios-SHA256SUMS`. Existing mismatched assets are never replaced. The [packager](../../scripts/ios/package.py) verifies the unsigned device archive, entitlements, architecture, bundle metadata and executable bit. It rejects symlinks, signed payloads, duplicate destinations and mismatched versions. Use a fresh output directory for each attempt. Do not distribute the simulator or store rehearsal archives.
