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
uv run --locked --group test python -c \
  'from monori.server.postgres.graph.runner import plan; print(plan("0049"), end="")' >"$work/amounts.sql"
uv run --locked --group test python -c \
  'from monori.server.postgres.graph.runner import plan; print(plan("0050"), end="")' >"$work/push.sql"
uv run --locked --group test python -c \
  'from monori.server.postgres.graph.runner import plan; print(plan("0051"), end="")' >"$work/receipts.sql"
echo "d1428a1119d7d86c18cec3a9a1b7e1e61fd929641cd47cdb8cc9c9cbf85f117d  $work/plan.sql" | shasum -a 256 -c -
echo "d438e547895374ad99baf308487ba0af51ee1825aa959f388039e90db2bdbedf  $work/receipts.sql" | shasum -a 256 -c -
echo "71ad651d14c7e5641d17dc046dfbf28b69b9274823d79adb054ead209265f47c  $work/push.sql" | shasum -a 256 -c -
echo "588546e86eaece574c4ab93caea759394656de737569a362ef21f5d33a90372f  $work/amounts.sql" | shasum -a 256 -c -
"$work/squawk" "$work/plan.sql"
echo "PostgreSQL 0048:0052 shadow REVIEW: onboarding table and runtime grant, financial create receipt and push tables and references; nullable BIGINT additions on transactions (ACCESS EXCLUSIVE); Squawk passed in ${SECONDS}s including setup. Not a shared write approval." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
