#!/bin/bash
# Destination only. Never print rows, connection settings or a private dump.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ -z ${ECON_TEST_RUN-} ]] || exit 2
folder=.local/dev/db-backups
[[ ! -L $folder ]] || exit 2
mkdir -p "$folder"
temp=$(mktemp "$folder/.dump.XXXXXXXX")
trap 'rm -f -- "$temp"' EXIT
infra/vultr/ssh.sh econ-rust 'sudo -n bash -se' > "$temp" <<'BACKUP'
set -euo pipefail
[[ $(hostname -s) == econ-rust && ! -e /var/www/econmingle.com ]] || exit 91
cd /opt/econ-rust
grep -qx econ-rust-private-v1 .dev-identity
cd current
exec site/ops/compose.sh exec -T --user postgres db pg_dump -Fc -U postgres -d econdev --exclude-table-data=public.staff_invites --exclude-table-data=public.automation_keys --exclude-table-data=public.ability_keys
BACKUP
docker run --pull=never --network none --rm -i postgres:17-bookworm pg_restore --list < "$temp" |
  awk '/ TABLE DATA public /{names[$7]=1} END { if (!names["articles"]||!names["versions"]||!names["media"]||!names["media_objects"]) exit 1 }'
digest=$(shasum -a 256 "$temp" | cut -d' ' -f1)
[[ $digest =~ ^[0-9a-f]{64}$ ]]
name="$folder/$(date -u +%Y%m%dT%H%M%SZ)-${digest:0:12}.dump"
ln "$temp" "$name"
echo "Private development DB dump verified at $name"
