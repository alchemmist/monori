#!/usr/bin/env bash
# Run from the repository root. Never install test roots on an existing device.
set -euo pipefail
umask 077
app=mobile/src-tauri/gen/apple/build/app_iOS.xcarchive/Products/Applications/Monori.app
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
sim=$(xcrun simctl create 'Monori HTTPS review' "${REVIEW_DEVICE:-com.apple.CoreSimulator.SimDeviceType.iPhone-17e}" "${REVIEW_RUNTIME:-com.apple.CoreSimulator.SimRuntime.iOS-27-3}")
if [[ ${1:-} == --build ]]; then
  echo "Booting disposable simulator during build at ${SECONDS}s"
  xcrun simctl boot "$sim"
  make ios-simulator
fi
[[ $(plutil -extract CFBundleIdentifier raw "$app/Info.plist") == io.monori.app.debug ]]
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
endpoint=https://127.0.0.1:49241/api/auth/oidc/status
probe() {
  curl --fail --silent --max-time 1 --noproxy '*' --cacert "$work/ca.pem" "$endpoint" >/dev/null
}
check_server() {
  if ! kill -0 "$server" 2>/dev/null; then
    echo "Review server exited before the UI test. Check the startup log and port 49241." >&2
    exit 1
  fi
}
deadline=$((SECONDS + 15))
until probe; do
  check_server
  if ((SECONDS >= deadline)); then
    echo "Review server did not become ready at $endpoint within 15 seconds." >&2
    exit 1
  fi
  sleep 0.1
done
check_server
echo "Waiting for simulator at ${SECONDS}s"
xcrun simctl bootstatus "$sim" -b
xcrun simctl keychain "$sim" add-root-cert "$work/ca.pem"
echo "Installing application at ${SECONDS}s"
xcrun simctl install "$sim" "$app"
xcrun simctl ui "$sim" appearance "${REVIEW_THEME:-light}"
xcrun simctl bootstatus "$sim" -b
check_server
if ! probe; then
  echo "Review HTTPS endpoint stopped responding during simulator setup: $endpoint" >&2
  exit 1
fi
cp -R mobile/ios/review "$work/review"
cp mobile/ios/https-review/Ledger.swift "$work/review/Tests/"
cd "$work/review"
xcodegen generate
status=0
selection=ReviewUI/Ledger/testRegistration
if [[ ${REVIEW_SMOKE:-false} == true ]]; then selection=ReviewUI/Ledger/testConnection; fi
echo "Starting $selection at ${SECONDS}s"
xcodebuild test -scheme ReviewUI -destination "id=$sim" -parallel-testing-enabled NO \
  -collect-test-diagnostics never -only-testing:"$selection" -resultBundlePath "$evidence/Ledger.xcresult" || status=$?
echo "Finished XCTest at ${SECONDS}s (status $status)"
if [[ -d $evidence/Ledger.xcresult ]]; then
  xcrun xcresulttool export attachments --path "$evidence/Ledger.xcresult" --output-path "$evidence/screens" || {
    if [[ $status == 0 ]]; then status=1; fi
  }
fi
trap - EXIT
cleanup
exit "$status"
