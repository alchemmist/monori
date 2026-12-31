#!/usr/bin/env bash
# Disposable hosted Linux runners only. Do not change a developer's SDK.
set -euo pipefail
[[ ${RUNNER_KIND:-} == github-hosted ]]
export JAVA_HOME="$JAVA_HOME_17_X64"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$PATH"
[[ -x $JAVA_HOME/bin/java && -x $JAVA_HOME/bin/javac ]] || {
  echo '::error::Missing hosted JDK 17'
  exit 1
}
command -v sdkmanager >/dev/null || {
  echo '::error::Missing Android SDK command-line tools on the hosted runner'
  exit 1
}
echo "JAVA_HOME=$JAVA_HOME_17_X64" >>"$GITHUB_ENV"
echo "$JAVA_HOME_17_X64/bin" >>"$GITHUB_PATH"
[[ $(npm --version) == 11.6.2 ]] || npm install -g npm@11.6.2
case ${ABI:-arm64-v8a} in
arm64-v8a) target=aarch64-linux-android ;;
x86_64) target=x86_64-linux-android ;;
*) exit 2 ;;
esac
rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --component rustfmt,clippy --target "wasm32-unknown-unknown,$target"
scripts/install-wasm-bindgen.sh
wasm-bindgen --version
sdkmanager --install 'platforms;android-36' 'build-tools;36.0.0' 'ndk;28.2.13676358'
if [[ ${ABI:-} == x86_64 ]]; then
  sudo setfacl -m "u:$USER:rw" /dev/kvm
  sdkmanager --install emulator 'system-images;android-36;default;x86_64'
fi
