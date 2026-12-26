#!/usr/bin/env bash
set -euo pipefail
HADOLINT_VERSION=2.12.0
HADOLINT_SHA256=56de6d5e5ec427e17b74fa48d51271c7fc0d61244bf5c90e828aab8362d55010
ACTIONLINT_VERSION=1.7.12
SHFMT_VERSION=3.10.0
bindir="${RUNNER_TEMP:?}/monori-linters"
mkdir -p "$bindir"
cd "$bindir"
case "${1:-}" in
shellcheck)
  curl -fsSL --retry 3 https://archive.ubuntu.com/ubuntu/pool/universe/s/shellcheck/shellcheck_0.9.0-1_amd64.deb -o shellcheck.deb
  echo "eadf78f4dfcb1a271f47a9be5e38d124dffe9d4fea74956fab34e8c3e322a854  shellcheck.deb" | sha256sum -c -
  dpkg-deb -x shellcheck.deb .
  mv usr/bin/shellcheck .
  ;;
shfmt)
  shfmt_bin="shfmt_v${SHFMT_VERSION}_linux_amd64"
  curl -sSfL "https://github.com/mvdan/sh/releases/download/v${SHFMT_VERSION}/${shfmt_bin}" -o "${shfmt_bin}"
  curl -sSfL "https://github.com/mvdan/sh/releases/download/v${SHFMT_VERSION}/sha256sums.txt" -o shfmt_sha256sums.txt
  grep " ${shfmt_bin}\$" shfmt_sha256sums.txt | sha256sum -c -
  mv "${shfmt_bin}" shfmt
  ;;
hadolint)
  curl -sSfL "https://github.com/hadolint/hadolint/releases/download/v${HADOLINT_VERSION}/hadolint-Linux-x86_64" -o hadolint
  echo "${HADOLINT_SHA256}  hadolint" | sha256sum -c -
  ;;
actionlint)
  tarball="actionlint_${ACTIONLINT_VERSION}_linux_amd64.tar.gz"
  curl -sSfL "https://github.com/rhysd/actionlint/releases/download/v${ACTIONLINT_VERSION}/${tarball}" -o "${tarball}"
  curl -sSfL "https://github.com/rhysd/actionlint/releases/download/v${ACTIONLINT_VERSION}/actionlint_${ACTIONLINT_VERSION}_checksums.txt" -o actionlint_checksums.txt
  grep " ${tarball}\$" actionlint_checksums.txt | sha256sum -c -
  tar -xzf "${tarball}" actionlint
  ;;
*)
  echo "Expected shellcheck, shfmt, hadolint or actionlint" >&2
  exit 2
  ;;
esac
chmod 0755 "$1"
