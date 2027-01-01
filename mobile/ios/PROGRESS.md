# iOS verification record

[Rollout for #233](https://github.com/alchemmist/monori/issues/233#issuecomment-8254104230)

- Implemented: standalone Swift session and bounded HTTPS transport. The shared Tauri workspace moved to `mobile` in #917; the Swift package remains independent.
- Host verified: macOS 27.3.1 arm64, Swift 6.4.4, `make ios-test` (seven tests including parameterized synthetic cases); `npm --prefix mobile test` (four baseline bridge tests). Rust device and simulator targets installed.
- Simulator verified: Xcode 27.3, iOS 27.3, disposable iPhone 17. The unsigned ARM64 Tauri app launched, opened Dashboard and saved a synthetic expense visible in Transactions. See [simulator automation](Simulator.md). This does not verify physical devices, performance or authenticated sessions.
- Production is blocked. Do not sign the demo. Integrate and test the native session, Keychain, browser return and synthetic server writes before enabling accounts.
- For TestFlight, the owner needs an active Apple Developer team, accepted agreements, an explicit App ID and matching App Store Connect record for `io.monori.app`. Confirm the team ID and availability of that identifier first. Prepare an Apple Distribution identity with its private key, an App Store Connect provisioning profile for that team and ID, and an upload API key with issuer and key IDs. Keep backups encrypted outside Git. A dedicated protected main-only signing environment is required before provisioning secrets; no upload workflow exists yet. Do not use the debug identifier or publish a store IPA as an installable GitHub asset. Testers need TestFlight and an invitation after processing and any required beta review.
