#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp ci/compute/qg.yaml "$work/qg.yaml"
qg generate --root "$work"
qg validate --root "$work"
source_file="$work/.github/workflows/quality-graph-push.yml"
[[ $(grep -c '^  compute-probe:$' "$source_file") == 1 ]]
[[ $(grep -c 'SOCRAT_COMPUTE_TOKEN' "$source_file") == 1 ]]
[[ $(grep -c 'actions/upload-artifact@v7$' "$source_file") == 1 ]]
if grep -Eq 'actions/checkout@|^    environment:|pull_request' "$source_file"; then exit 1; fi
[[ $(grep -c '^      - main$' "$source_file") == 1 ]]
[[ $(grep -c '^  cancel-in-progress: true$' "$source_file") == 1 ]]
sed -e '1d' -e 's/^name: Quality Graph (push)$/name: Socrat Compute probe/' \
  -e '/^      - main$/a\
    paths:\
      - ci/compute/**\
      - .github/workflows/socrat-compute.yml' \
  -e 's/^  cancel-in-progress: true$/  cancel-in-progress: false/' \
  -e '/^  compute-probe:$/a\
    environment: {name: socrat-compute, deployment: false}' \
  -e 's|actions/upload-artifact@v7$|actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9|' \
  "$source_file" >"$work/probe.yml"
target=.github/workflows/socrat-compute.yml
case ${1:---check} in
--check) diff -u "$target" "$work/probe.yml" ;;
--write) cp "$work/probe.yml" "$target" ;;
*) exit 2 ;;
esac
