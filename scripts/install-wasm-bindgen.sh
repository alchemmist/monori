#!/usr/bin/env bash
# Linux builders use the same release as the Rust bindings in Cargo.lock.
set -euo pipefail
version=0.2.131
arch=$(uname -m)
case "$arch" in
x86_64) digest=98086fb6ceb07d67906c476c7d1ea86fa1a0c6b8ccf5d1023acdaf7088fec862 ;;
aarch64) digest=7fee020e871fe4dc66dbda572e7a12f3d7d8178e026f7f287802d0c44daf5b42 ;;
*)
  echo "Unsupported builder: $arch" >&2
  exit 1
  ;;
esac
bundle=wasm-bindgen-$version-$arch-unknown-linux-musl
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl -fsSL --retry 3 "https://github.com/wasm-bindgen/wasm-bindgen/releases/download/$version/$bundle.tar.gz" -o "$tmp/cli.tar.gz"
echo "$digest  $tmp/cli.tar.gz" | sha256sum -c -
tar -C "$tmp" -xzf "$tmp/cli.tar.gz" "$bundle/wasm-bindgen"
install -m 755 "$tmp/$bundle/wasm-bindgen" "${CARGO_HOME:-$HOME/.cargo}/bin/wasm-bindgen"
