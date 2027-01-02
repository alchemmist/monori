#!/usr/bin/env bash
# Registry authentication is supplied by the publishing job, not by the build.
set -euo pipefail
out=${1:?OCI archive directory}
[[ ${GITHUB_SHA:?source SHA} =~ ^[a-f0-9]{40}$ ]]
(cd "$out" && sha256sum --check SHA256SUMS)
repos=(ghcr.io/alchemmist/monori harbor.socrat.alchemmist.xyz/monori/monori)
dest_flags=()
src_flags=()
if [[ ${2:-} == --rehearse-local ]]; then
  dest_flags=(--dest-tls-verify=false)
  src_flags=(--src-tls-verify=false)
  repos=(localhost:58129/mirror/monori localhost:58129/harbor/monori)
fi
# Retry interrupted registry transfers; every copy uses an immutable source.
transfer=$(dirname "$0")/registry-transfer.sh
copy_image() {
  local delay failure=75
  for delay in 0 5 15; do
    if ((delay)); then sleep "$delay"; fi
    if bash "$transfer" skopeo copy "$@"; then
      return 0
    elif [[ $? != 75 ]]; then
      failure=1
    fi
  done
  if [[ $failure == 75 && -n ${GITHUB_OUTPUT:-} ]]; then
    echo 'transient=true' >>"$GITHUB_OUTPUT"
  fi
  return 1
}
manifest='{}'
for component in front back sync; do
  digest=''
  for repo in "${repos[@]}"; do
    if [[ $repo == harbor.socrat.alchemmist.xyz/monori/monori ]]; then
      published=$(jq -er --arg role "$component" '.[$role]' "$out/harbor.json")
    else
      copy_image "${dest_flags[@]}" --all --preserve-digests --digestfile "$out/$component.digest" \
        "oci-archive:$out/$component.tar" "docker://$repo:$component-$GITHUB_SHA"
      published=$(cat "$out/$component.digest")
    fi
    [[ $published =~ ^sha256:[0-9a-f]{64}$ ]]
    if [[ -n $digest && $digest != "$published" ]]; then
      echo "Registry digest mismatch for $component" >&2
      exit 1
    fi
    digest=$published
  done
  manifest=$(jq -c --arg key "$component" --arg value "$digest" '. + {($key): $value}' <<<"$manifest")
done
printf '%s\n' "$manifest" >"$out/images.json"
if [[ ${2:-} == --immutable-only ]]; then exit 0; fi
# Legacy compose consumers still follow the rolling component tags. Create
# these from immutable registry references, after all immutable pushes pass.
for component in front back sync; do
  for repo in "${repos[@]}"; do
    digest=$(jq -er --arg key "$component" '.[$key]' "$out/images.json")
    copy_image "${src_flags[@]}" "${dest_flags[@]}" --all --preserve-digests "docker://$repo@$digest" "docker://$repo:$component"
  done
done
