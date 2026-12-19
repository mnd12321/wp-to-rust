#!/bin/bash
# Uses the connection profile pinned to the new development host, independent of the WP account.
set -euo pipefail
cd "$(dirname "$0")/../.."
cfg=.local/dev/ssh.cfg
test -f "$cfg" && test -s .local/dev/known_hosts || { echo '개발 서버 연결 설정을 확인하세요.' >&2;exit 2; }
exec ssh -F "$cfg" -o StrictHostKeyChecking=yes "$@"
