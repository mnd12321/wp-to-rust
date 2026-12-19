#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for image in postgres:17-bookworm caddy:2.10-alpine; do docker image inspect "$image" >/dev/null; done
test -x ../dist/bin/server
./compose.sh up -d --wait db
./migrate.sh
./compose.sh run -T --rm --no-deps prepare
./compose.sh run -T --rm --no-deps site --enroll-media
./compose.sh up -d --no-deps --force-recreate site gateway
for n in {1..40}; do
 if curl --noproxy '*' -sf --max-time 2 http://127.0.0.1:"${ECON_LOOP_PORT:-4280}"/health | grep -qx ok; then
   ./compose.sh exec -T site test -w /media
   echo 'Private editor ready';exit 0;fi
 sleep 1
done
./compose.sh logs --tail=8 site gateway
exit 1
