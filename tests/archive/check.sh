#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
template=.local/dev/archive
site/ops/cargo.sh build --offline --locked --example archive -j 2
args=()
if [[ ${1-} == --amp ]];then args=(--amp);fi
gzip -dc "$template/posts.jsonl.gz" |
  docker run -i --rm --network none --read-only --pull=never --memory 768m --cap-drop=ALL --user 65534:65534 \
    --entrypoint /check -v "$PWD/.local/dev/build/debug/examples/archive:/check:ro" \
    postgres:17-bookworm ${args[@]+"${args[@]}"}
