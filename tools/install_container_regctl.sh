#!/usr/bin/env bash
set -euo pipefail
archive=${1:?regctl destination required}
curl --fail --silent --show-error --location --retry 2 \
  https://github.com/regclient/regclient/releases/download/v0.11.7/regctl-linux-amd64 \
  -o "$archive"
echo "3737fbbdd791e04e7a831640b681f3397a376498e80e2ad9b1b2d27296f239bc  $archive" | sha256sum --check
chmod +x "$archive"
