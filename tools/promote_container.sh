#!/usr/bin/env bash
# Copy the tested digest; verify each target tag's exact index and child manifest bytes.
set -euo pipefail
regctl=${1:?regctl required}
bundle=${2:?bundle directory required}
expected_receipt_hash=${3:?expected receipt hash required}
source_sha=${4:?source SHA required}
version=${5:?version required}
mode=${6:?rehearse or publish required}
case "$mode" in rehearse|publish) ;; *) exit 2;; esac
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
archive="$bundle/candidate.tar"
receipt="$bundle/receipt.json"
candidate="ocidir://$tmp/candidate:tested"

[[ "$expected_receipt_hash" =~ ^[0-9a-f]{64}$ ]]
echo "$expected_receipt_hash  $receipt" | sha256sum --check
jq -e '{index, amd64, arm64}' "$receipt" > "$tmp/identities.json"
python3 -m tools.container_release receipt "$archive" "$tmp/identities.json" \
  "$source_sha" "$version" > "$tmp/resealed.json"
cmp "$receipt" "$tmp/resealed.json"
digest=$(jq -er .index "$receipt")

"$regctl" image import "$candidate" "$archive"
test "$("$regctl" image digest "$candidate")" = "$digest"
"$regctl" manifest get "$candidate@$digest" --format raw-body > "$tmp/index.json"
python3 -m tools.container_index "$tmp/index.json" --expect "$digest" > "$tmp/imported.json"
jq -S . "$tmp/identities.json" > "$tmp/expected.json"
jq -S . "$tmp/imported.json" > "$tmp/actual.json"
cmp "$tmp/expected.json" "$tmp/actual.json"

if [[ "$mode" == "publish" ]]; then
  # No arbitrary registry or source ref from workflow input.
  [[ "${GITHUB_REPOSITORY_OWNER:?}" =~ ^[a-zA-Z0-9-]+$ ]]
  target="ghcr.io/${GITHUB_REPOSITORY_OWNER,,}/tg-video-downloader"
  # Resolve annotated and lightweight tags from the remote again, immediately before a write.
  refs=$(git ls-remote --exit-code origin "refs/tags/$version" "refs/tags/$version^{}")
  resolved=$(awk -v ref="refs/tags/$version" '
    $2 == ref { plain=$1 }
    $2 == ref "^{}" { peeled=$1 }
    END { print peeled ? peeled : plain }' <<< "$refs")
  test "$resolved" = "$source_sha"
else
  target="ocidir://$tmp/destination"
  # Seed a disposable OCI repository to exercise the same tag listing and guard as GHCR.
  "$regctl" image copy "$candidate@$digest" "$target:rehearsal-seed"
fi

# Read must succeed before writing: do not interpret auth/network errors as missing tags.
tags_present=$("$regctl" tag ls "$target")
if grep -Fxq -- "$version" <<< "$tags_present"; then
  test "$("$regctl" image digest "$target:$version")" = "$digest" || {
    echo "::error::version image already exists with a different digest; use a new release tag"
    exit 1
  }
fi

verify_tag() {
  local tag=$1 child
  test "$("$regctl" image digest "$target:$tag")" = "$digest"
  "$regctl" manifest get "$target:$tag" --format raw-body > "$tmp/remote.json"
  cmp "$tmp/index.json" "$tmp/remote.json"
  while IFS= read -r child; do
    "$regctl" manifest get "$target@$child" --format raw-body > "$tmp/child.json"
    echo "${child#sha256:}  $tmp/child.json" | sha256sum --check
  done < <(jq -er '.manifests[].digest' "$tmp/index.json")
  echo "Verified $tag -> $digest (both platforms and their attestations)"
}

tags=$(python3 -m tools.container_release tags "$version")
while IFS= read -r tag; do
  "$regctl" image copy "$candidate@$digest" "$target:$tag"
  # Do not change stable/latest if the version upload or its verification failed.
  verify_tag "$tag"
done <<< "$tags"
