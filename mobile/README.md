# Monori Mobile

`common/` holds the shared mobile screens and styles. Vite selects the native bridge and update integration from `ios/platform/` in `ios` mode and `android/platform/` otherwise. The Tauri project stays under `src-tauri/`, including its Gradle project. The web store and MFK remain outside this workspace.

For the offline iPhone demo, follow the [iOS Simulator guide](ios/Simulator.md) to generate the local target and run the smoke test.

## Tauri 2 Android preview

This replaces the direction of the Compose iteration, **not an upgrade for private installations yet**. Debug installs as `io.monori.app.debug`. The unsigned release targets `io.monori.app`, the same ID as Compose: do not uninstall or replace a real session to try this. Only ARM64 has been built and exercised.

## Bundled demo

Choose **Open demo** on the first screen. No host, server, credentials or ADB forwarding are needed. This uses the shared web `/demo/dashboard` route and `web/src/demo/household.json` through `createDemoView`. Changes live in memory only. Use **⋯ → Exit demo** to reload the connection screen without signing out of a native account. The mobile bootstrap is deliberately independent of the authenticated web demo.

## Build and run

Use Node 22+, npm, Rust stable with `aarch64-linux-android` and `wasm32-unknown-unknown`, wasm-bindgen-cli matching the repository lockfile, JDK 17, Android SDK 36, build-tools 36, NDK 28.2.13676358, and a recent Android System WebView (Chromium 120+). Set `JAVA_HOME`, `ANDROID_HOME` and add platform-tools to PATH. From the repository root:

```sh
export NDK_HOME="$ANDROID_HOME/ndk/28.2.13676358"
rustup target add aarch64-linux-android wasm32-unknown-unknown
npm ci --prefix web
make mfk-web
cd mobile
npm ci
npm test
npm run tauri android build -- --debug --apk --target aarch64
(cd src-tauri/gen/android && ./gradlew :app:lintUniversalDebug -x :app:rustBuildUniversalDebug)
# Only after checking adb devices -l and the named disposable AVD:
adb -s "$ANDROID_SERIAL" emu avd name
adb -s "$ANDROID_SERIAL" install -r src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
adb -s "$ANDROID_SERIAL" shell am start -n io.monori.app.debug/io.monori.app.MainActivity
```

Run `npm run tauri android build -- --apk --target aarch64` separately for the **unsigned** optimized build. Never build both variants concurrently (the tooling swaps a JNI symlink). Gradle lint above uses Rust artifacts already produced by the CLI. Keep the checked-in Android project; do not reinitialize it or use a remote dev URL. If manually changing targets, verify SDK licenses, generated code and the embedded `.so`. The CLI generates Wry bindings during the Android build.

## Automated verification

Run `make android-smoke` on an isolated emulator host. See the [release runbook](android/RELEASE.md) for pinned tooling, temporary signing, CI, key recovery and metadata verification. Never install a test APK over a private installation.

## Boundaries

- Vite resolves selected mobile pages in place of their desktop counterparts; the original pages remain available for the Dashboard, management, budget editing, categories, rules and settings. Web sources are not copied. The build packages the existing Rust MFK **WASM** binding; no second money kernel or JNI adapter is used here. `npm run build` alone produces assets, not an Android application.
- Tauri serves local assets under `https://tauri.localhost`. The main-frame-only AndroidX message listener and OkHttp carry API calls to the selected HTTPS origin and prefix. Redirects are off. Only debug accepts the loopback fixture. Debug enables WebView inspection; never use it for private data. No new server CORS policy or browser cookie is required.
- The web store sees an opaque session handle, not the native bearer. App storage references are redirected to RAM. A remembered address is not proof of identity. With no biometric opt-in, a cold launch needs authentication. Strong biometric enrollment under ⋯ uses Keystore AES-GCM with endpoint binding, no-backup storage, and a prompt on unlock. Signing out or connecting anew discards enrollment. There is no durable offline queue or guaranteed draft restoration after process death. Changes pending confirmation must be checked in the ledger before retrying.
- OIDC is for the compiled callback host (`ORG_GRADLE_PROJECT_monoriCallbackHost`, default `monori.alchemmist.xyz`), HTTPS `/oidc/callback`, external browser, in-memory state + transaction and one-shot finish. Configure verified Android App Links with the actual application ID and signing fingerprint. This is separate from the Compose return path. No public deployment or live identity-provider verification has been performed. Do not send real credentials through a test endpoint.
- Debug captures use the WebView inspector on synthetic data. `FLAG_SECURE` remains on. Android file export handles attached XLSX download links through CreateDocument, up to 24 MiB. Test imports and downloads with the intended document provider before relying on them. See [progress](android/PROGRESS.md) for limitations.

## Browser return (0.3.1+)

Prefer Android App Links. On a test installation open **Browser not returning to Monori? → Open link settings → In the app → Add link**, select the callback host and start a fresh sign-in. If another Monori build owns the link, check its defaults first. Firefox may also require allowing external apps. Never publish a debug fingerprint as a trusted production association.

Deploy the matching web callback for the browser fallback. No API or IdP redirect change is required. Native authorization prefixes the random state with `monori-debug.` or `monori-app.` for the browser leg only. The page clears the query and attempts a package-specific Android intent once, retaining **Open Monori** for browsers requiring a gesture. This marker is routing information, not proof of identity. The app matches the entire pending value before consuming it and posts the original state from memory to finish. Old web pages cannot route the debug build reliably. Restart sign-in after updating; an old browser tab is not a new sign-in.

On disposable test systems only, for compatibility with a callback that hardcodes `package=io.monori.app`, use a test-signed **release variant** on an isolated device. Compare the signer of the installed test APK and candidate with `apksigner verify --print-certs` before updating. This replaces Compose in place, not the side-by-side `io.monori.app.debug` build. It does not import Compose sessions. Do not remove private installations to resolve signing conflicts. Disable the separate debug app on the test device and select the callback host for the updated package. Validate the automatic redirect and the published button separately. Never distribute a development-signed APK as a production release.

## In-app updates (staged)

Settings shows the installed version. Demo simulates checks, download and installation offline. Real checks require a build-time `ORG_GRADLE_PROJECT_monoriUpdateKey` (base64 of the raw 32-byte Ed25519 public key); without it, discovery fails before network access. Never put signing keys in the build. Daily checks are opt-in. Installation requires user action and Android confirmation.

Keep production checks unconfigured until [protocol v1](android/RELEASE.md) discovery, strict schema validation and a signed two-build upgrade have been verified. This draft reads the first page only; pagination, caching and rate-limit handling are outstanding.
