#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
profile=debug
args=()
if [[ ${ECON_PROFILE-} == release ]];then profile=release;args=(--release);fi
site/ops/cargo.sh build --locked --offline -j 2 ${args[@]+"${args[@]}"}
mkdir -p site/dist/bin
install -m 755 .local/dev/build/"$profile"/econmingle site/dist/bin/server.next
mv site/dist/bin/server.next site/dist/bin/server
