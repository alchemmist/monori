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
