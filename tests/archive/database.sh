#!/bin/bash
# Offline-only, disposable rehearsal. Never stage its data as a deployable instance.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
export ECON_TEST_RUN="$$" ECON_LOOP_PORT=4281 ECON_INTEGRATION_TEST=disposable
if [[ -n $(docker volume ls -q --filter "label=com.docker.compose.project=econmingle-check-$ECON_TEST_RUN") ]];then exit 2;fi
cleanup(){
  [[ $ECON_TEST_RUN == "$$" && $ECON_LOOP_PORT == 4281 ]] || exit 2
  site/ops/compose.sh down -v >/dev/null
  rmdir ".local/dev/test-vault/$ECON_TEST_RUN" 2>/dev/null || :
}
trap cleanup EXIT
site/ops/restart.sh
python3 tests/archive/replay.py
python3 tests/archive/verify_sitemaps.py archive 4281
python3 tests/archive/verify_feeds.py
python3 tests/archive/verify_desk.py
python3 tests/archive/verify_search.py 4281
python3 tests/archive/verify_routes.py
