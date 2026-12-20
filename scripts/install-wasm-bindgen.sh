#!/usr/bin/env bash
# Linux builders use the same release as the Rust bindings in Cargo.lock.
set -euo pipefail
version=0.2.130
arch=$(uname -m)
case "$arch" in
x86_64) digest=9687f3bb551b9f66f37ed32a40d7913a00f7962db653054e56857bc306c3227f ;;
aarch64) digest=99ffc93ce80081b91632e2b539b782821a8f3439ab0fddc645287462b2f55d3d ;;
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
