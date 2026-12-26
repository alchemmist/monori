#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp ci/frontend-shadow/qg.yaml "$work/qg.yaml"
qg generate --root "$work"
qg validate --root "$work"
source_file="$work/.github/workflows/quality-graph-push.yml"
[[ $(grep -c '^  frontend-.*:$' "$source_file") == 2 ]]
[[ $(grep -c 'SOCRAT_COMPUTE_TOKEN' "$source_file") == 1 ]]
[[ $(grep -c 'actions/upload-artifact@v7$' "$source_file") == 2 ]]
if grep -Eq '^    environment:|pull_request' "$source_file"; then exit 1; fi
sed -e '1d' -e 's/^name: Quality Graph (push)$/name: Frontend absolute budgets (shadow)/' \
    -e '/^      - main$/a\
    paths:\
      - web/**\
      - server/**\
      - common/**\
      - mfk/**\
      - docs/**\
      - deploy/**\
      - tools/frontend-perf/**\
      - scripts/frontend-shadow.sh\
      - ci/frontend-shadow/**\
      - .github/workflows/frontend-shadow.yml\
      - Makefile\
      - Cargo.*\
      - pyproject.toml' \
    -e '/^  frontend-hosted:$/a\
    if: github.ref_protected \&\& vars.SOCRAT_FRONTEND_SHA != github.sha' \
    -e '/^  frontend-compute:$/a\
    if: github.ref_protected \&\& vars.SOCRAT_FRONTEND_SHA == github.sha\
    environment: socrat-frontend' \
    -e 's|actions/upload-artifact@v7$|actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9|' \
    "$source_file" >"$work/frontend.yml"
target=.github/workflows/frontend-shadow.yml
case ${1:---check} in
    --check) diff -u "$target" "$work/frontend.yml" ;;
    --write) cp "$work/frontend.yml" "$target" ;;
    *) exit 2 ;;
esac
