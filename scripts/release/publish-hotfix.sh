#!/usr/bin/env bash
# Run only from the trusted workflow checkout, never from the image source.
set -euo pipefail
[[ ${SHA:?} =~ ^[0-9a-f]{40}$ && ${GITHUB_RUN_ID:?} =~ ^[0-9]+$ ]]
registry=harbor.socrat.alchemmist.xyz
repo=$registry/monori/monori
roles=(front back sync)
mode=${1:-hotfix}
transfer=$(dirname "$0")/registry-transfer.sh
[[ $mode == hotfix || $mode == --release ]]
for role in "${roles[@]}"; do
  if [[ ! -s $role.tar ]]; then
    echo "::error::Missing $role.tar for $SHA. Re-run all jobs to rebuild expired archives." >&2
    exit 1
  fi
  tar -xOf "$role.tar" index.json | jq -er '
    .manifests | select(length == 1) | .[0].digest | select(test("^sha256:[0-9a-f]{64}$"))' >"$role.digest"
done

auth=$(mktemp -d)
trap 'rm -rf "$auth"' EXIT
export REGCTL_CONFIG="$auth/config.json"
# Limit the duration of a single ingress request even on a slow runner link.
regctl registry set "$registry" --blob-max 4194304 --blob-chunk 4194304 --skip-check
printf '%s' "$PASSWORD" | regctl registry login "$registry" --user "$USERNAME" --pass-stdin
unset PASSWORD USERNAME

publish() {
  local role=$1 digest tag delay actual failure=75
  digest=$(cat "$role.digest")
  tag="$repo:hotfix-$role-$GITHUB_RUN_ID-${digest#sha256:}"
  if [[ $mode == --release ]]; then tag="$repo:$role-$SHA"; fi
  for delay in 0 5 15 30; do
    if ((delay)); then
      echo "::warning::Retrying $role in ${delay}s" >&2
      sleep "$delay"
    fi
    # A previous attempt may have completed the manifest before losing its response.
    if [[ $(regctl image digest "$tag" 2>/dev/null || true) != "$digest" ]]; then
      bash "$transfer" regctl image import "$tag" "$role.tar" || {
        if [[ $? != 75 ]]; then failure=1; fi
        continue
      }
    fi
    failure=1
    actual=$(regctl image digest "$tag") || continue
    if [[ $actual != "$digest" ]]; then
      echo "::error::Manifest digest mismatch for $role" >&2
      return 1
    fi
    if regctl image inspect "$repo@$digest" --platform linux/amd64 --format raw-body |
      jq -e --arg sha "$SHA" '.config.Labels["org.opencontainers.image.revision"] == $sha and .os == "linux" and .architecture == "amd64"' >/dev/null; then
      echo "$role verified: $digest"
      return 0
    fi
  done
  echo "::error::Could not publish and verify $role" >&2
  return "$failure"
}

# Start the largest image first. Never emit pins if any worker fails.
pids=()
for role in sync back front; do
  publish "$role" &
  pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do
  wait "$pid" || {
    if [[ $? == 75 && $failed != 1 ]]; then failed=75; else failed=1; fi
  }
done
if [[ $mode == --release && $failed == 75 && -n ${GITHUB_OUTPUT:-} ]]; then
  echo 'transient=true' >>"$GITHUB_OUTPUT"
fi
if ((failed)); then exit 1; fi
output=images.json
if [[ $mode == --release ]]; then output=harbor.json; fi
jq -n --arg front "$(cat front.digest)" --arg back "$(cat back.digest)" \
  --arg sync "$(cat sync.digest)" '{$front,$back,$sync}' >"$output"
cat "$output" >>"$GITHUB_STEP_SUMMARY"
