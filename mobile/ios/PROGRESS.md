# iOS verification record

[Rollout for #233](https://github.com/alchemmist/monori/issues/233#issuecomment-8254104230)

- Implemented: standalone Swift session and bounded HTTPS transport. This is independent of the Android workspace migration; #913 still edits the Android bridge and build inputs.
- Host verified: macOS 27.3.1 arm64, Swift 6.4.4, `make ios-test` (seven tests including parameterized synthetic cases); `cd android/mobile && npm test` (four baseline bridge tests). Rust device and simulator targets installed.
- iOS build and Simulator blocked: Command Line Tools only, no full Xcode or simctl runtime. No screenshots, performance measurements, device, signing or production verification. Android APK and browser regression suites not run.
- Next: reconcile #913 on main before relocating the shared Tauri workspace. Verify both adapters, offline demo, session lifecycle and synthetic server writes before enabling real accounts.
