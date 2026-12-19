#!/bin/bash
# Exercise the private archive sample only in this process's disposable, empty project.
set -euo pipefail
cd "$(dirname "$0")/../.."
export ECON_TEST_RUN="$$" ECON_LOOP_PORT=4281 ECON_INTEGRATION_TEST=disposable
if [[ -n $(docker volume ls -q --filter "label=com.docker.compose.project=econmingle-check-$ECON_TEST_RUN") ]];then exit 2;fi
cleanup(){
  [[ $ECON_TEST_RUN == "$$" && $ECON_LOOP_PORT == 4281 ]] || exit 2
  site/ops/compose.sh down -v >/dev/null
  rmdir ".local/dev/test-vault/$ECON_TEST_RUN" 2>/dev/null || :
}
trap cleanup EXIT
site/ops/restart.sh
python3 -B tests/dev/sample_load.py disposable
python3 -B tests/dev/sample_verify.py 4281
node tests/browser/archive-edit.mjs
