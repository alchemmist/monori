#!/usr/bin/env bash
# Only the registry writers may request another round, never a deployment.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for delay in 0 30 60; do
  if ((delay)); then
    echo "::warning::Transient registry failure; rechecking candidate in ${delay}s"
    sleep "$delay"
    (
      mkdir "$work/$delay"
      cd "$work/$delay"
      unset USERNAME PASSWORD
      GITHUB_OUTPUT=/dev/null python3 -I "$GITHUB_WORKSPACE/scripts/release/train.py" retry
    )
    (cd "$RUNNER_TEMP/images" && sha256sum --check SHA256SUMS)
  fi
  : >"$work/result"
  if env -u GH_TOKEN GITHUB_OUTPUT="$work/result" "$@"; then exit 0; fi
  [[ $(cat "$work/result") == transient=true ]] || exit 1
done
exit 1
