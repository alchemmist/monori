#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
case "$(uname -s)-$(uname -m)" in
Linux-x86_64)
  platform=linux-x64
  digest=375bf3d208936ea3832a940fbf487f9651d66504b110a8b68cb9619af37d8d77
  ;;
Linux-aarch64)
  platform=linux-arm64
  digest=adca0189c5b9d3fc87bbfbe9016d9c9bdaef8feae6b7a79a1d357e1ee1c56ebd
  ;;
Darwin-arm64)
  platform=darwin-arm64
  digest=056e34f00423f8865a8f6620a926b21c99d90428e4dd39842fdb059b3a7e5af4
  ;;
*)
  echo 'Unsupported Squawk platform' >&2
  exit 1
  ;;
esac
curl --proto '=https' --proto-redir '=https' -fsSL --max-time 120 --retry 1 \
  "https://github.com/sbdchd/squawk/releases/download/v2.77.0/squawk-$platform" -o "$work/squawk"
echo "$digest  $work/squawk" | shasum -a 256 -c -
chmod 700 "$work/squawk"
shasum -a 256 -c scripts/pgtests/history.sha256
uv run --locked --group test python -m monori.server.postgres.graph >"$work/plan.sql"
cat "$work/plan.sql"
echo "a87e88edc4cdd5ef859e2fdfcf62d1737970c92a3712e83213c15687b3e4c78f  $work/plan.sql" | shasum -a 256 -c -
"$work/squawk" "$work/plan.sql"
echo "PostgreSQL 0048:0050 shadow REVIEW: nullable BIGINT additions on transactions (ACCESS EXCLUSIVE), onboarding table, users FK and runtime grant; Squawk passed in ${SECONDS}s including setup. Not a shared write approval." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
