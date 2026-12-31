#!/usr/bin/env bash
# Run from the repository root. Never install test roots on an existing device.
set -euo pipefail
umask 077
app=mobile/src-tauri/gen/apple/build/app_iOS.xcarchive/Products/Applications/Monori.app
[[ $(plutil -extract CFBundleIdentifier raw "$app/Info.plist") == io.monori.app.debug ]]
work=$(mktemp -d)
evidence=$(mktemp -d)
server=''
sim=''
cleanup() {
  if [[ -n $server ]]; then kill "$server" 2>/dev/null || true; fi
  if [[ -n $sim ]]; then
    xcrun simctl shutdown "$sim" || true
    xcrun simctl delete "$sim"
  fi
  rm -rf "$work"
}
trap cleanup EXIT
printf 'Synthetic review evidence: %s\n' "$evidence"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -keyout "$work/ca.key" -out "$work/ca.pem" \
  -subj '/CN=Monori disposable simulator test' -addext 'basicConstraints=critical,CA:TRUE' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign' 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -keyout "$work/key.pem" -out "$work/tls.csr" -subj '/CN=localhost' 2>/dev/null
printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\n' >"$work/ext"
openssl x509 -req -in "$work/tls.csr" -CA "$work/ca.pem" -CAkey "$work/ca.key" -days 1 \
  -out "$work/cert.pem" -extfile "$work/ext"
rm "$work/ca.key"
"${REVIEW_PYTHON:-.venv/bin/python}" scripts/ios/https_review.py "$work" &
server=$!
sim=$(xcrun simctl create 'Monori HTTPS review' "${REVIEW_DEVICE:-com.apple.CoreSimulator.SimDeviceType.iPhone-17e}" "${REVIEW_RUNTIME:-com.apple.CoreSimulator.SimRuntime.iOS-27-3}")
xcrun simctl bootstatus "$sim" -b
kill -0 "$server"
curl --fail --silent --show-error --noproxy '*' --cacert "$work/ca.pem" https://127.0.0.1:49241/api/auth/oidc/status >/dev/null
xcrun simctl keychain "$sim" add-root-cert "$work/ca.pem"
xcrun simctl install "$sim" "$app"
xcrun simctl ui "$sim" appearance "${REVIEW_THEME:-light}"
cp -R mobile/ios/review "$work/review"
cp mobile/ios/https-review/Ledger.swift "$work/review/Tests/"
cd "$work/review"
xcodegen generate
xcodebuild test -scheme ReviewUI -destination "id=$sim" -parallel-testing-enabled NO \
  -only-testing:ReviewUI/Ledger -resultBundlePath "$evidence/Ledger.xcresult"
xcrun xcresulttool export attachments --path "$evidence/Ledger.xcresult" --output-path "$evidence/screens"
