#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
client=infra/vultr/ssh.sh
socket_dir="${HOME}/.ssh"
socket="$socket_dir/econ-rust-preview.sock"
test -d "$socket_dir" || exit 2
if [[ ${1-} == close ]];then
 "$client" -S "$socket" -O exit econ-rust
 exit
fi
if ! "$client" -S "$socket" -O check econ-rust 2>/dev/null;then
 "$client" -fNM -S "$socket" -L 127.0.0.1:4280:127.0.0.1:4280 econ-rust
fi
curl -fsS --noproxy '*' --max-time 10 http://127.0.0.1:4280/health | grep -qx ok
echo 'http://127.0.0.1:4280/desk'
