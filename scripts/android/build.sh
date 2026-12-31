#!/usr/bin/env bash
# Run from repository root in an exclusive checkout. Never use signing credentials here.
set -euo pipefail
export NDK_HOME="$ANDROID_HOME/ndk/28.2.13676358"
export PATH="$ANDROID_HOME/build-tools/36.0.0:$PATH"
version=${VERSION:-0.0.11}
export ABI=${ABI:-arm64-v8a}
case $ABI in
arm64-v8a) target=aarch64 ;;
x86_64) target=x86_64 ;;
*) exit 2 ;;
esac
out=$(mktemp -d)
echo "Isolated Android build: $out"
cd android/mobile
project=src-tauri/gen/android
apks=$project/app/build/outputs/apk/universal
cp src-tauri/{Cargo.toml,Cargo.lock,tauri.conf.json} "$out/"
trap 'cp "$out"/{Cargo.toml,Cargo.lock,tauri.conf.json} src-tauri/' EXIT
build() {
  python3 ../../scripts/android/version.py "$1"
  npm run tauri android build -- --apk --target "$target"
  test -s dist/index.html
  test -s dist/assets/mfk_wasm_bg-*.wasm
  test -s dist/assets/demoData-*.js
  cp "$apks/release/app-universal-release-unsigned.apk" "$out/$2.apk"
}
if [[ ${1:-} == debug ]]; then
  npm run tauri android build -- --debug --apk --target "$target"
  aapt dump badging "$apks/debug/app-universal-debug.apk" >"$out/debug"
  grep "package: name='io.monori.app.debug'" "$out/debug"
  (cd "$project" && ./gradlew :app:lintUniversalDebug :app:testUniversalDebugUnitTest -x :app:rustBuildUniversalDebug)
  cargo clippy --locked --manifest-path src-tauri/Cargo.toml --target aarch64-linux-android --lib -- -D warnings
  exit
fi
extra=()
if [[ ${1:-} == smoke ]]; then
  build 0.0.0 older
  extra=("$out/older.apk")
fi
build "$version" unsigned
(
  cd ../..
  bash scripts/android/sign.sh test "$version" "$out/unsigned.apk" "$out/test" ${extra[@]+"${extra[@]}"}
  if [[ $ABI == arm64-v8a ]]; then
    python3 scripts/android/rehearse.py "$out/test" "$version"
  fi
  if [[ ${1:-} == smoke ]]; then
    bash scripts/android/emulator.sh "$out/test" "$version"
  fi
  if [[ $ABI == arm64-v8a && -n ${GITHUB_OUTPUT:-} ]]; then
    echo "path=$out/unsigned.apk" >>"$GITHUB_OUTPUT"
    echo "sha=$(shasum -a 256 "$out/unsigned.apk" | cut -d' ' -f1)" >>"$GITHUB_OUTPUT"
  fi
)
