#!/bin/bash
set -eu
cd "$(dirname "$0")"
case $(uname) in
  Darwin) host=darwin-x86_64 ;;
  Linux) host=linux-x86_64 ;;
  *) exit 1 ;;
esac
for abi in arm64-v8a x86_64; do
  arch=$abi
  if [ "$abi" = arm64-v8a ]; then arch=aarch64; fi
  target=$arch-linux-android
  clang="$1/toolchains/llvm/prebuilt/$host/bin/${target}26-clang"
  if ! test -x "$clang"; then echo "Missing NDK compiler: $clang" >&2; exit 1; fi
  RUSTFLAGS="-C linker=$clang -C link-arg=-Wl,-z,max-page-size=16384" cargo build --target-dir target --release --locked --target "$target"
  mkdir -p "$2/$abi"
  cp "target/$target/release/libmonori_android.so" "$2/$abi/"
done
