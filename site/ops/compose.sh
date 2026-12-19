#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export COMPOSE_DISABLE_ENV_FILE=1
export ECON_CONFIG_DIR="$PWD"
if [[ -d ../../.pg-access ]];then
  ECON_CONFIG_DIR=$(cd ../../.pg-access && pwd -P)
  for f in pg_hba.conf pg_ident.conf;do cmp -s "$f" "$ECON_CONFIG_DIR/$f" || exit 92;done
fi
if [[ -n ${ECON_TEST_RUN-} ]];then
 [[ $ECON_TEST_RUN =~ ^[0-9]+$ ]] || exit 2
 project="econmingle-check-$ECON_TEST_RUN"
 export ECON_LOOP_PORT=4281
else
 project=econmingle-private
 export ECON_LOOP_PORT=4280
fi
if [[ -n ${ECON_TEST_RUN-} ]]; then
 export ECON_VAULT_DIR="$PWD/../../.local/dev/test-vault/$ECON_TEST_RUN"
else
 export ECON_VAULT_DIR="$PWD/../../.local/dev/vault"
fi
if [[ ! -d $ECON_VAULT_DIR ]];then mkdir -p "$ECON_VAULT_DIR";fi
exec docker compose --env-file /dev/null --project-name "$project" -f compose.yaml "$@"
