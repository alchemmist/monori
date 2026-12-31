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

Initialize only in a clean checkout. Use `xcrun simctl list runtimes available` before building. Create a disposable device, install the simulator `.app` with `xcrun simctl install <udid> <app>` and launch with `xcrun simctl launch <udid> io.monori.app.debug`. Do not target an arbitrary booted device.
