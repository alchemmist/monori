#!/usr/bin/env bash
# Run from the repository root in an exclusive checkout, without Apple credentials.
set -euo pipefail
export HOMEBREW_NO_AUTO_UPDATE=1
cd mobile
project=src-tauri/gen/apple
if [[ -e $project || -L $project ]]; then
  echo "Move $project aside or use a clean checkout before building iOS." >&2
  exit 1
fi
unset VITE_MONORI_PERSONAL
case $1 in
simulator)
  args=(--debug --target aarch64-sim)
  ;;
release | personal)
  if [[ $1 == personal ]]; then export VITE_MONORI_PERSONAL=1; fi
  args=(--target aarch64)
  ;;
*) exit 2 ;;
esac
config=$(python3 ../scripts/ios/release.py "$1")
# Xcode compiles macOS host dependencies as well as the iOS target.
# A target-filtered fetch misses embed_plist on a clean runner.
cargo fetch --locked --manifest-path src-tauri/Cargo.toml
export CARGO_NET_OFFLINE=true
npm run tauri ios init -- --ci --skip-targets-install --config "$config"

# Tauri's template ships its own icon, not the configured desktop PNG.
icons=$(mktemp -d)
trap 'rm -rf "$icons"' EXIT
npm run tauri icon -- src-tauri/icons/icon.png --output "$icons" --ios-color '#ef5a17'
magick mogrify -alpha off -strip "$icons"/ios/*.png
cp "$icons"/ios/*.png "$project/Assets.xcassets/AppIcon.appiconset/"
cp src-tauri/PrivacyInfo.xcprivacy "$project/app_iOS/"
mkdir -p "$project/app_iOS/ru.lproj"
cp src-tauri/ru.lproj/InfoPlist.strings "$project/app_iOS/ru.lproj/"
(cd "$project" && xcodegen generate)
python3 ../scripts/ios/release.py "$1" --capabilities
npm run tauri ios build -- --ci --no-sign --archive-only --config "$config" "${args[@]}"
python3 ../scripts/ios/release.py "$1" --verify
