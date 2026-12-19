#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p .local/dev/build .local/cargo-cache
net=none
if [[ ${1-} == fetch ]]; then net=bridge; fi
opts=()
if [[ ${ECON_BUILD_VM-} == 1 ]];then opts=(--memory=2250m --cpus=1.75);fi
exec docker run --rm ${opts[@]+"${opts[@]}"} --pull=never --network="$net" -e ECON_RELEASE="${ECON_RELEASE:-local}" -e CARGO_HOME=/cache -e CARGO_TARGET_DIR=/build \
  -v "$PWD/site:/src" -v "$PWD/.local/cargo-cache:/cache" -v "$PWD/.local/dev/build:/build" \
  -w /src rust:1-slim-bookworm cargo "$@"
