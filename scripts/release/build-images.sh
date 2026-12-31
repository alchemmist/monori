#!/usr/bin/env bash
# Build once; publish-image jobs must consume these exact OCI archives.
set -euo pipefail
out=${1:?output directory}
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]]
mkdir -p "$out"
pids=()
for component in sync back front; do
  (
    started=$SECONDS
    docker buildx build --platform linux/amd64 --file "deploy/Dockerfile.$component" \
      --build-arg "SOURCE_REVISION=$GITHUB_SHA" --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      --output "type=oci,dest=$out/$component.tar" .
    printf 'OCI %s: %ss, %s bytes\n' "$component" "$((SECONDS - started))" "$(wc -c <"$out/$component.tar")"
  ) &
  pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do
  wait "$pid" || failed=1
done
((failed == 0))
(cd "$out" && sha256sum front.tar back.tar sync.tar >SHA256SUMS)
