#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
template=.local/dev/archive
site/ops/cargo.sh build --offline --locked --example archive -j 2
args=()
case ${1-} in
  --blocks) [[ ! -t 1 ]] || { echo 'Pipe projections to the offline editor test' >&2; exit 2; }; args=("$1");;
  --amp|--heads|--release-amp) args=("$1");;
  "") ;;
  *) echo "check.sh [--amp|--heads|--release-amp|--blocks]" >&2; exit 2;;
esac
if (( $# > 2 )) || [[ $# -eq 2 && $2 != --combined ]]; then
  echo "Expected optional --combined as second argument" >&2
  exit 2
fi
if [[ ${2-} == --combined ]]; then args+=(--combined); fi
{
  if [[ ${1-} == --release-amp ]]; then
    PYTHONPATH=tools/transfer python3 -c 'import channels,json; print(json.dumps(channels.extract()))'
  fi
  gzip -dc "$template/posts.jsonl.gz"
  if [[ ${2-} == --combined ]]; then gzip -dc "$template/delta/posts.jsonl.gz"; fi
} |
  docker run -i --rm --network none --read-only --pull=never --memory 768m --cap-drop=ALL --user 65534:65534 \
    --entrypoint /check -v "$PWD/.local/dev/build/debug/examples/archive:/check:ro" \
    postgres:17-bookworm ${args[@]+"${args[@]}"}
