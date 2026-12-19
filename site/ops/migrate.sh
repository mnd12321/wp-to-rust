#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for migration in ../migrations/[0-9]*.sql; do ./psql.sh < "$migration"; done
