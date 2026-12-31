#!/bin/bash
set -eu
cd "$(dirname "$0")"
apk=${1:-app/build/outputs/apk/debug/app-debug.apk}
case $(uname) in
  Darwin) host=darwin-x86_64 ;;
  Linux) host=linux-x86_64 ;;
  *) exit 1 ;;
esac
bin="$ANDROID_HOME/ndk/28.2.13676358/toolchains/llvm/prebuilt/$host/bin"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
abis=$(unzip -Z1 "$apk" | awk -F/ '/^lib\/.*\.so$/ {print $2}' | LC_ALL=C sort -u)
expected=$(printf 'arm64-v8a\nx86_64')
if [[ "$abis" != "$expected" ]]; then echo "Unexpected native ABI set: $abis" >&2; exit 1; fi
for abi in arm64-v8a x86_64; do
  unzip -p "$apk" "lib/$abi/libmonori_android.so" > "$temp/lib.so"
  "$bin/llvm-nm" -D "$temp/lib.so" | grep ' T Java_io_monori_app_Kernel_calculate$'
  "$bin/llvm-objdump" -p "$temp/lib.so" | awk '/LOAD/ {seen=1; split($NF, a, /\*\*/); if (a[2]+0 < 14) bad=1} END {exit (!seen || bad)}'
done
"$ANDROID_HOME/build-tools/35.0.0/zipalign" -c -P 16 4 "$apk"
