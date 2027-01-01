#!/usr/bin/env bash
set -euo pipefail
export ANDROID_AVD_HOME
ANDROID_AVD_HOME=$(mktemp -d)
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$PATH"
export ANDROID_SERIAL=emulator-5578
name="ReleaseCheck$$"
export CHECK_AVD="$name"
if adb devices | grep -q "^$ANDROID_SERIAL"; then exit 1; fi
printf 'no\n' | avdmanager create avd -n "$name" -k "system-images;android-36;default;${ABI:-arm64-v8a}" -d pixel_6
"$ANDROID_HOME/emulator/emulator" -avd "$name" -port 5578 -no-window -no-audio -no-snapshot -gpu swiftshader -no-boot-anim &
pid=$!
trap 'kill "$pid" || true; wait "$pid" || true; rm -rf "$ANDROID_AVD_HOME"' EXIT
for _ in {1..180}; do
  kill -0 "$pid"
  if [[ $(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') == 1 ]]; then break; fi
  sleep 2
done
adb -s "$ANDROID_SERIAL" emu avd name | tr -d "\r" | grep -Fx "$name"
adb root
adb wait-for-device
# AOSP applies resource overlays after reporting boot completion.
sleep 10
# Keep the disposable WebView in reduced motion during accessibility snapshots.
for scale in animator_duration_scale transition_animation_scale window_animation_scale; do
  adb shell settings put global "$scale" 0
done
adb shell wm dismiss-keyguard
adb shell input keyevent 82
python3 scripts/android/smoke.py "$@"
