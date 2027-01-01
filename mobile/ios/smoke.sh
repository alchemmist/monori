#!/usr/bin/env bash
# Run after an unsigned ARM64 simulator build in this checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
app=src-tauri/gen/apple/build/arm64-sim/Monori.app
[[ $(plutil -extract CFBundleIdentifier raw "$app/Info.plist") == io.monori.app.debug ]]
[[ $(plutil -extract DTPlatformName raw "$app/Info.plist") == iphonesimulator ]]
runtime=$(xcrun simctl list runtimes available -j | python3 -c '
import json, sys
versions = [r for r in json.load(sys.stdin)["runtimes"]
            if r["identifier"].startswith("com.apple.CoreSimulator.SimRuntime.iOS-")]
print(max(versions, key=lambda r: tuple(map(int, r["version"].split("."))))["identifier"])')
review=$(mktemp -d)
device=''
cleanup() {
  if [[ -n $device ]]; then
    xcrun simctl delete "$device"
  fi
  rm -rf "$review"
}
trap cleanup EXIT
cp -R ios/review/. "$review/"
device=$(xcrun simctl create "Monori smoke $$" com.apple.CoreSimulator.SimDeviceType.iPhone-17 "$runtime")
xcrun simctl bootstatus "$device" -b
xcrun simctl install "$device" "$app"
cd "$review"
xcodegen generate
xcodebuild test -scheme ReviewUI -destination "id=$device" -parallel-testing-enabled NO \
  -derivedDataPath "$review/DerivedData" -only-testing:ReviewUI/Review/testDemo
