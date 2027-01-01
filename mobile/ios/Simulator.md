# Local simulator review

Use `make ios-simulator` in a clean checkout after [toolchain setup](RELEASE.md). The debug bundle `io.monori.app.debug` supports real accounts. Never enter private credentials. Use only a disposable synthetic HTTPS server, or choose Open demo for an offline session. The app is `mobile/src-tauri/gen/apple/build/app_iOS.xcarchive/Products/Applications/Monori.app`.

Initialize only in a clean checkout. Use `xcrun simctl list runtimes available` before building. Create a disposable device, install the simulator `.app` with `xcrun simctl install <udid> <app>` and launch with `xcrun simctl launch <udid> io.monori.app.debug`. Do not target an arbitrary booted device.

## Smoke test

With the review app installed on a dedicated iPhone 17 simulator in portrait (English, US locale), set `SIM_ID` to its UDID. Run from `mobile/`:

```sh
review=$(mktemp -d)
cp -R ios/review/. "$review/"
(cd "$review" && xcodegen generate && xcodebuild test -scheme ReviewUI -destination "id=$SIM_ID" -parallel-testing-enabled NO)
```

Verified locally with Xcode 27.3 and iOS 27.3: launch, Open demo, Dashboard, enter `100,50`, save and find the expense in Transactions. The keyboard previously left the next heading beneath the status bar. Restore the scroll offset when the form unmounts and reset it for explicit menu navigation. The smoke test activates Menu by name and attaches screenshots. The server consent test cancels before any request to the reserved example.invalid host. Simulator results do not cover device signing, production sessions or physical performance.

## Authenticated HTTPS regression

The [application CI job](../../.github/workflows/ios.yml) selects the newest installed iOS runtime on an Apple Silicon runner and a disposable iPhone 17. It boots the simulator during `make ios-simulator`. For PRs limited to [budget/year views, page/component styles and docs](../../scripts/ios/review_scope.py), the smoke test verifies the server trust prompt and arrival at login, then stops. For other PRs, manual runs and releases it runs the ledger test below, moves the generated simulator project into runner temporary storage, then initializes a fresh device project with the same checkout and toolchain. Neither unsigned archive nor the synthetic test evidence is published. This verifies build and synthetic workflows, not TestFlight readiness.

After `make ios-simulator`, run `uv sync --locked --group test` and `scripts/ios/https-review.sh` from the checkout root with OpenSSL 3+ on PATH. Reserve loopback TCP port 49241. The script creates its own simulator, adds a temporary localhost test authority **only there**, verifies the FastAPI listener with that authority and runs `Ledger` against a fresh SQLite database. It removes its own simulator and temporary key material on exit. Never use an existing device or host keychain for the test certificate. Keep the printed results directory private: XCUITest logs and video may include synthetic inputs. The script tries to export attachments even on test failure. Delete the private results directory after inspecting or archiving the evidence. No APNs keys, Apple signing or staging server required.

The ledger test waits for the exact decimal input and dismisses the software keyboard when its Done control is available before tapping Save once. On Save timeout inspect the private `SaveTimeout` screenshot and accessibility tree. A slow or failed acknowledgement must never trigger another tap. The runner retains XCTest results and explicit screenshots locally but disables automatic failure sysdiagnoses, which can stall teardown and collect unrelated system data. Network-driven assertions allow the 50-second native resource deadline plus a UI turn. The synthetic HTTPS status message includes only the method and status, not paths, credentials or message bodies. Separate ledger-read traces include route paths. A timeout is a failure, not evidence that the transaction was rejected.

Set `REVIEW_DEVICE=com.apple.CoreSimulator.SimDeviceType.iPhone-18-Pro-Max` and `REVIEW_THEME=dark` for a larger dark run. Override `REVIEW_RUNTIME` with an installed simulator runtime identifier. The test visits registration, income and expense creation, the mobile menu pages, edit and delete, search, background lock, invalid password, cold login and persisted rows, logout, a second account and isolated Demo. It does not assert categorized balances, biometric unlock or remote notification receipt. Unsigned Simulator builds cannot persist biometric secrets without a keychain access group; only missing entitlement during cleanup is tolerated on Simulator.
