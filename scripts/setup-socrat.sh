#!/usr/bin/env bash
set -euo pipefail
root="$RUNNER_TEMP/monori-tools"
mkdir -p "$root/usr/bin"
cd "$root"
fetch() {
  curl -fsSL --connect-timeout 8 --max-time 60 --retry 1 --proto '=https' "$1" -o package || return 1
  echo "$2  package" | sha256sum -c -
}
ubuntu() {
  fetch "https://archive.ubuntu.com/ubuntu/pool/$1" "$2" ||
    fetch "https://mirrors.edge.kernel.org/ubuntu/pool/$1" "$2"
  dpkg-deb -x package .
}
case "$1" in
checks)
  command -v make >/dev/null
  {
    echo "UV_PYTHON=/usr/bin/python3"
    echo "CARGO_BUILD_JOBS=2"
    echo "MUTATION_JOBS=2"
    echo "NPM_CONFIG_PREFER_OFFLINE=true"
    echo "NPM_CONFIG_FETCH_TIMEOUT=60000"
    echo "NPM_CONFIG_FETCH_RETRY_MAXTIMEOUT=15000"
    echo "NPM_CONFIG_MAXSOCKETS=8"
  } >>"$GITHUB_ENV"
  ;;
publish)
  ubuntu main/g/gpgme1.0/libgpgme11t64_1.18.0-4.1ubuntu4_amd64.deb b3640068e8af3becf16faec886ff139880736ed23a7fc605c1f0cece405a5606
  ubuntu universe/s/skopeo/skopeo_1.13.3+ds1-2build2_amd64.deb f0046fcaab3d291d0df2715886b14e26077a52536b945af2b93a50f0db650a6b
  ubuntu universe/g/golang-github-containers-common/golang-github-containers-common_0.57.4+ds1-2_all.deb 4bdf6cfb9d301d2d679b26e7a92a972245b54bb648e8f751074f5baf43afd72f
  mkdir -p "$HOME/.config/containers"
  cp etc/containers/policy.json "$HOME/.config/containers/"
  echo "LD_LIBRARY_PATH=$root/usr/lib/x86_64-linux-gnu" >>"$GITHUB_ENV"
  ;;
release)
  fetch https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_linux_amd64.tar.gz 09e70fd99387e52be0194131aafbac111d3404970ccc0a936f77654bba5f691e
  tar -xzf package --strip-components=2 -C usr/bin gh_2.108.0_linux_amd64/bin/gh
  ;;
*) exit 2 ;;
esac
rm -f package
echo "$root/usr/bin" >>"$GITHUB_PATH"
