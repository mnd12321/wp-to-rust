#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec ./compose.sh exec -T --user postgres db psql -X --set ON_ERROR_STOP=1 -U postgres -d econdev "$@"
