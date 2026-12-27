#!/usr/bin/env bash
set -euo pipefail

[[ "$PR" =~ ^[1-9][0-9]{0,9}$ && "$SHA" =~ ^[0-9a-f]{40}$ ]] || exit 1
origin="https://monori-pr-$PR.kosm.socrat.alchemmist.xyz"
observer="https://monori-rollout-status.kosm.socrat.alchemmist.xyz/status/monori-pr-$PR"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

fetch() {
  local code
  code=$(curl -q -fsS --proto '=https' --max-time 8 --max-filesize 16384 \
    -H 'Cache-Control: no-cache' -o "$tmp/$2" -w '%{http_code}' "$1") || return 1
  [[ "$code" == 200 ]]
}

minimum=${1:-0}
[[ "$minimum" =~ ^[0-9]{1,16}$ ]] || exit 1
for attempt in {1..5}; do
  if fetch "$observer" status &&
    fetch "$origin/beta-revision.txt?probe=$(date +%s)-$attempt" revision &&
    printf '%s\n' "$SHA" | cmp -s - "$tmp/revision" &&
    observation=$(jq -ces --arg origin "$origin" --arg sha "$SHA" --argjson minimum "$minimum" '
      select(length == 1) | .[0] |
      select(.sha == $sha and .ready == true and .argoSync == "Synced" and .argoHealth == "Healthy") |
      select(.workload.sample | type == "number" and . > $minimum and . <= (now * 1000) and . >= ((now - 35) * 1000)) |
      .workload.digest as $digest |
      {origin:$origin, revision:.sha, ready:.ready, generation:.workload.generation,
       sample:.workload.sample, images:{front:$digest, back:$digest, sync:$digest}}
    ' "$tmp/status" 2>/dev/null); then
    printf '%s\n' "$observation"
    exit 0
  fi
  if [[ "$attempt" != 5 ]]; then sleep 12; fi
done
echo 'No fresh, healthy Kosm observation matching the public revision' >&2
exit 1
