#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export RUSTUP_TOOLCHAIN=1.100.0
rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --component rustfmt,clippy --target wasm32-unknown-unknown
scripts/install-wasm-bindgen.sh
make mfk-web
if [[ -n ${GITHUB_ENV:-} ]]; then
  echo "RUSTUP_TOOLCHAIN=$RUSTUP_TOOLCHAIN" >>"$GITHUB_ENV"
fi
