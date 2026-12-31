#!/usr/bin/env bash
# Archive the exact outputs checked by mfk-runtime, without rebuilding them.
set -euo pipefail
out=${1:?output directory}
# Only subsequent steps read GITHUB_ENV. The parity wheel and replay use 3.15;
# QG's locked lupa has Linux wheels for 3.14 but only source for 3.15.
if [[ ${QG_NODE_ID:-} == mfk-parity && -n ${GITHUB_ENV:-} ]]; then
  echo 'UV_PYTHON=3.14' >>"$GITHUB_ENV"
fi
revision=$(git rev-parse HEAD)
if [[ $revision != "${GITHUB_SHA:-$revision}" ]]; then
  echo "MFK checkout $revision does not match GITHUB_SHA $GITHUB_SHA" >&2
  exit 1
fi
version=$(cargo metadata --locked --format-version 1 --no-deps | jq -er '.packages[] | select(.name == "mfk") | .version')
host=$(rustc -vV | awk '/^host:/ {print $2}')
name="mfk-$version-$host-$revision"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$out" "$stage/mfk/web" "$stage/mfk/scenarios"
shopt -s nullglob
wheels=(target/mfk-wheels/monori_mfk-"$version"-*.whl)
if [[ ${#wheels[@]} != 1 ]]; then
  echo 'Expected exactly one verified MFK wheel' >&2
  exit 1
fi
cp target/release/mfk-cli "${wheels[0]}" "$stage/mfk/"
cp target/mfk-web/mfk_wasm{.js,.d.ts,_bg.wasm,_bg.wasm.d.ts} "$stage/mfk/web/"
cp mfk/tests/scenarios/{refunds,snapshots}.json "$stage/mfk/scenarios/"
cp mfk/INVARIANTS.md "$stage/mfk/"
(
  cd "$stage/mfk"
  jq -n --arg version "$version" --arg commit "$revision" --arg host "$host" \
    '{version:$version,commit:$commit,host:$host}' >manifest.json
  sha256sum manifest.json INVARIANTS.md mfk-cli monori_mfk-*.whl web/* scenarios/* >SHA256SUMS
)
tar -C "$stage" -czf "$out/$name.tar.gz" mfk
(cd "$out" && sha256sum "$name.tar.gz" >"$name.tar.gz.sha256")
mkdir "$stage/check"
tar -C "$stage/check" -xzf "$out/$name.tar.gz"
(
  cd "$stage/check/mfk"
  sha256sum -c SHA256SUMS
  ./mfk-cli replay scenarios/refunds.json
  ./mfk-cli replay scenarios/snapshots.json
)
