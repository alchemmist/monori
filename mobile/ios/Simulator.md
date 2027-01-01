# Local simulator review

This target only opens the offline demo. No signing or real account adapter is required. The iOS overlay builds a Safari bundle in `dist-ios` and uses `io.monori.app.debug`. Do not distribute this target.

With full Xcode, a matching iOS Simulator runtime, XcodeGen, CocoaPods and the Rust simulator target installed, run from the repository root:

```sh
npm ci --prefix web
make mfk-web
cd mobile
npm ci
npm run build:ios-ui
npm run tauri ios init -- --ci --skip-targets-install
npm run tauri ios build -- --debug --target aarch64-sim --no-sign
```

Run `bash ios/smoke.sh` from `mobile/` after the build. The script checks the debug bundle ID and simulator platform, creates an isolated iPhone 17 on the latest installed iOS runtime, installs the local bundle, runs the synthetic XCTest below and deletes its own device. Use an Apple Silicon Mac with iOS 26 or newer installed. For manual review instead, follow the steps below.

[iOS simulator verification](../../.github/workflows/ios.yml) runs the Swift tests and this unsigned build and smoke on relevant pull requests or manual dispatch. It does not publish or validate an authenticated client. Do not provision signing secrets for this workflow.

The last CI step also compiles an unsigned device archive. To reproduce it after the simulator smoke, install `rustup target add aarch64-apple-ios` and run `npm run tauri ios build -- --target aarch64 --no-sign` from `mobile/`. The command replaces the local Xcode archive. The resulting ARM64 `iphoneos` binary still uses `io.monori.app.debug`; the unsigned `Monori.ipa` is not installable on a standard iPhone and must not be published.

Initialize only in a clean checkout. Use `xcrun simctl list runtimes available` before building. Create a disposable device, install the simulator `.app` with `xcrun simctl install <udid> <app>` and launch with `xcrun simctl launch <udid> io.monori.app.debug`. Do not target an arbitrary booted device.

## Smoke test

With the review app installed on a dedicated iPhone 17 simulator in portrait (English, US locale), set `SIM_ID` to its UDID. Run from `mobile/`:

```sh
review=$(mktemp -d)
cp -R ios/review/. "$review/"
(cd "$review" && xcodegen generate && xcodebuild test -scheme ReviewUI -destination "id=$SIM_ID" -parallel-testing-enabled NO)
```

Verified locally with Xcode 27.3 and iOS 27.3: launch, Open demo, Dashboard, enter `100,50`, save and find the expense in Transactions. The keyboard previously left the next heading beneath the status bar. Restore the scroll offset when the form unmounts and reset it for explicit menu navigation. The menu still needs an accessibility fix; the smoke test uses a coordinate for this control. Simulator results do not cover device signing, production sessions or physical performance.
