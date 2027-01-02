#!/usr/bin/env bash
set -euo pipefail
umask 077
mode=$1 version=$2 unsigned=$3 out=$4
export PATH="$ANDROID_HOME/build-tools/36.0.0:$PATH"
abi=${ABI:-arm64-v8a}
keys=$(mktemp -d)
trap 'rm -rf "$keys"' EXIT
mkdir "$out"
keygen() {
  keytool -genkeypair -keystore "$1" -storetype PKCS12 -storepass:env STORE_PASSWORD \
    -alias monori -keyalg RSA -keysize 3072 -validity 10 -dname 'CN=Temporary Monori CI'
}
sign() {
  apksigner sign --ks "$1" --ks-key-alias monori --ks-pass env:STORE_PASSWORD \
    --v4-signing-enabled false --out "$2" "$3"
  apksigner verify "$2"
}
case "$mode" in
production)
  [[ $abi == arm64-v8a && ${GITHUB_REF:-} == refs/heads/main && ${GITHUB_REF_PROTECTED:-} == true ]]
  printf %s "${KEYSTORE_BASE64:?}" | openssl base64 -A -d >"$keys/store"
  printf '%s\n' "${UPDATE_KEY:?}" >"$keys/key"
  printf '%s\n' "${UPDATE_PUBLIC:?}" >"$keys/public"
  unset KEYSTORE_BASE64 UPDATE_KEY
  python3 scripts/android/pin.py "$unsigned" <"$keys/public"
  : "${STORE_PASSWORD:?}" "${CERT_SHA256:?}"
  ;;
test)
  export STORE_PASSWORD
  STORE_PASSWORD=$(openssl rand -hex 24)
  keygen "$keys/store"
  CERT_SHA256=$(keytool -exportcert -alias monori -keystore "$keys/store" -storepass:env STORE_PASSWORD | openssl dgst -sha256 -r | cut -d' ' -f1)
  if [[ -n ${REHEARSAL_KEY:-} ]]; then
    [[ $GITHUB_EVENT_NAME == workflow_dispatch && $REHEARSAL_KEY == "$RUNNER_TEMP/rehearsal.pem" ]]
    mv "$REHEARSAL_KEY" "$keys/key"
  else
    openssl genpkey -algorithm Ed25519 -out "$keys/key"
  fi
  openssl pkey -in "$keys/key" -pubout -out "$keys/public"
  if [[ -n ${REHEARSAL_KEY:-} ]]; then
    python3 scripts/android/pin.py "$unsigned" <"$keys/public"
  fi
  cp "$keys/public" "$out/test.pem"
  if [[ $# == 5 ]]; then
    sign "$keys/store" "$out/older.apk" "$5"
    keygen "$keys/other"
    sign "$keys/other" "$out/other.apk" "$unsigned"
  fi
  ;;
*) exit 2 ;;
esac
apk="$out/Monori-$version-$abi.apk"
sign "$keys/store" "$apk" "$unsigned"
if [[ $abi == arm64-v8a ]]; then
  python3 scripts/android/contract.py generate "$out" "$version" "$CERT_SHA256" "$keys/public" "$keys/key"
fi
