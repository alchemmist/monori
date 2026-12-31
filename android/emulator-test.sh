#!/bin/bash
# Start a dedicated AOSP image. Never target a user's attached device or existing AVD.
set -eu
cd "$(dirname "$0")"
: "${ANDROID_HOME:?Set ANDROID_HOME to the Android SDK root}"
export PATH="$ANDROID_HOME/platform-tools:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/emulator:$PATH"
case $(uname -m) in
  arm64|aarch64) abi=arm64-v8a ;;
  x86_64) abi=x86_64 ;;
  *) echo 'Unsupported emulator architecture' >&2; exit 1 ;;
esac
image="system-images;android-36;default;$abi"
if ! test -f "$ANDROID_HOME/system-images/android-36/default/$abi/system.img"; then
  echo "Install first: sdkmanager emulator '$image'" >&2
  exit 1
fi
./gradlew :app:assembleDebug :app:assembleDebugAndroidTest
./verify-apk.sh
ANDROID_AVD_HOME=$(mktemp -d)
export ANDROID_AVD_HOME
name="MonoriDisposable_$$"
port=${MONORI_EMULATOR_PORT:-5582}
[[ "$port" =~ ^[0-9]+$ ]] && (( port >= 5554 && port <= 5682 && port % 2 == 0 )) || exit 1
serial="emulator-$port"
if adb devices | grep -q "^$serial[[:space:]]"; then echo 'Emulator port occupied' >&2; exit 1; fi
cleanup() {
  if [[ -n ${pid:-} ]]; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" || true
  fi
  rm -rf "$ANDROID_AVD_HOME"
}
trap cleanup EXIT
printf 'no\n' | avdmanager create avd -n "$name" -k "$image" -d pixel_6
emulator -avd "$name" -port "$port" -no-window -no-audio -no-snapshot -gpu software &
pid=$!
for i in {1..120}; do
  kill -0 "$pid"
  if [[ $(adb -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') == 1 ]]; then break; fi
  sleep 2
done
[[ $(adb -s "$serial" shell getprop sys.boot_completed | tr -d '\r') == 1 ]]
[[ $(adb -s "$serial" emu avd name | head -1 | tr -d '\r') == "$name" ]]
adb -s "$serial" shell getconf PAGE_SIZE
adb -s "$serial" install app/build/outputs/apk/debug/app-debug.apk
adb -s "$serial" install -t app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
result=$(adb -s "$serial" shell am instrument -w io.monori.app.test/androidx.test.runner.AndroidJUnitRunner)
printf '%s\n' "$result"
grep -Eq 'OK \([1-9][0-9]* tests?\)' <<< "$result"
