#!/usr/bin/env bash
# Validate an OCI candidate locally, then prove OCI-to-OCI promotion preserves its digest.
set -euo pipefail
regctl=${1:?regctl executable required}
archive=${2:?OCI tar archive required}
version=${3:?expected version required}
build=${4:?expected build required}
[[ "$build" =~ ^([0-9a-f]{7}|[0-9a-f]{40})$ ]] || { echo "invalid build SHA" >&2; exit 1; }
build=${build:0:7}
tmp=$(mktemp -d)
cid=
cleanup() {
  if [[ -n "$cid" ]]; then docker rm -fv "$cid" >/dev/null || true; fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT

candidate="ocidir://$tmp/candidate:tested"
destination="ocidir://$tmp/promoted:release"
"$regctl" image import "$candidate" "$archive"
digest=$("$regctl" image digest "$candidate")
"$regctl" manifest get "$candidate@$digest" --format raw-body > "$tmp/index.json"
python3 -m tools.container_index "$tmp/index.json" --expect "$digest" > "$tmp/receipt.json"

for arch in amd64 arm64; do
  platform_digest=$(jq -er --arg arch "$arch" '.[$arch]' "$tmp/receipt.json")
  raw="$tmp/$arch.json"
  "$regctl" manifest get "$candidate@$platform_digest" --format raw-body > "$raw"
  echo "${platform_digest#sha256:}  $raw" | sha256sum --check
  config=$(jq -er '.config.digest | select(test("^sha256:[a-f0-9]{64}$"))' "$raw")
  image="tvd-promotion-test:$arch"
  "$regctl" image export "$candidate@$platform_digest" "$tmp/$arch.tar" --name "$image"
  docker image load --input "$tmp/$arch.tar"
  test "$(docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$image")" = "$config linux/$arch"
  # Run by image ID, not by a mutable alias; remove the empty anonymous data volume on exit.
  cid=$(docker run -d --platform "linux/$arch" --user 10001:10001 \
     --read-only --tmpfs /tmp:rw,size=64m --cap-drop ALL --security-opt no-new-privileges \
     --mount type=volume,destination=/data -p 127.0.0.1::8787 "$config")
  endpoint=$(docker port "$cid" 8787/tcp)
  for ((i=0; i<90; i++)); do
    if curl -fsS --max-time 3 "http://$endpoint/healthz" > "$tmp/health.json"; then break; fi
    if [[ $(docker inspect --format '{{.State.Running}}' "$cid") != true ]]; then break; fi
    sleep 1
  done
  if ! jq -e --arg version "$version" --arg build "$build" \
    'select(.version == $version and .build == $build)' "$tmp/health.json" >/dev/null \
    || [[ ! -s "$tmp/health.json" ]]
  then
    echo "::error::linux/$arch health or build identity did not match"
    exit 1
  fi
  test "$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' \
    -H 'content-type: application/json' -d '{"method":"login_state","params":[]}' \
    "http://$endpoint/rpc")" = 401
  test "$(docker exec "$cid" awk '/^Uid:/{print $2}' /proc/1/status)" = 10001
  docker exec --user 10001 "$cid" python -c \
    "from pathlib import Path; Path('/data/write-probe').write_text('ok')"
  docker exec "$cid" test -f /data/.setup-token
  docker rm -fv "$cid" >/dev/null
  cid=
done

# Only now copy, by the tested index digest. The OCIDIR destination is private to the runner.
"$regctl" image copy "$candidate@$digest" "$destination"
test "$("$regctl" image digest "$destination")" = "$digest"
"$regctl" manifest get "$destination" --format raw-body > "$tmp/promoted.json"
python3 -m tools.container_index "$tmp/promoted.json" --expect "$digest"
cmp "$tmp/index.json" "$tmp/promoted.json"
