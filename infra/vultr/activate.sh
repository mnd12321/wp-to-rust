#!/bin/bash
set -euo pipefail
umask 077
[[ $(hostname -s) == econ-rust && $(id -u) == 0 && ! -e /var/www/econmingle.com ]] || exit 91
[[ $1 =~ ^[0-9a-f]{64}$ && $2 =~ ^(full|check)$ ]] || exit 92
base=/opt/econ-rust
cd "$base"
grep -qx econ-rust-private-v1 .dev-identity
exec 9>deploy.lock
flock -n 9 || exit 93
tmp=$(mktemp "$base/.release.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
cat > "$tmp"
echo "$1  $tmp" | sha256sum -c --status || exit 94
release=$(mktemp -d "$base/releases/${1:0:12}.XXXXXX")
cd "$release"
umask 022
tar -mxf "$tmp" --no-same-owner
mkdir -p site/dist/assets
ln -s "$base/.local" .local
# PostgreSQL keeps the same config mount across releases with unchanged access rules.
access=$(cat site/ops/pg_hba.conf site/ops/pg_ident.conf | sha256sum | cut -d' ' -f1)
access_dir="$base/config/$access"
if [[ ! -d "$access_dir" ]];then
 mkdir -p "$access_dir"
 install -m 644 site/ops/pg_hba.conf site/ops/pg_ident.conf "$access_dir/"
fi
ln -s "$access_dir" .pg-access
export ECON_BUILD_VM=1 ECON_RELEASE="$1"
log="$base/logs/${release##*/}.log"
touch "$log" && chmod 600 "$log"
run_step(){
 echo "$1";shift
 if ! "$@" >> "$log" 2>&1;then
   echo "Stage failed, private log ${log##*/}" >&2
   exit 1
 fi
}
run_step 'Dependency verification' site/ops/cargo.sh fetch --locked
run_step 'Server unit tests' site/ops/cargo.sh test --offline --locked -j 2
run_step 'Native Linux release build' env ECON_PROFILE=release site/ops/build.sh
embedded="$(docker run --rm --network none --pull=never --entrypoint /server -v "$PWD/site/dist/bin/server:/server:ro" postgres:17-bookworm --build-id)"
[[ $embedded == "$1" ]] || { echo 'Build provenance mismatch';exit 94; }
run_step 'Disposable HTTP and scheduler tests' tests/dev/check.sh
grep -E ' OK$|^test result:' "$log" | tail -10
if [[ $2 == check ]];then echo 'Tested, development instance untouched';exit 0;fi
test -s site/dist/assets/desk.css && test -s site/dist/assets/desk.js || exit 95
prev=$(readlink -f "$base/current" || true)
rollback(){
 if [[ $prev == "$base/releases/"* && -x "$prev/site/ops/restart.sh" ]];then
   "$prev/site/ops/restart.sh" >> "$log" 2>&1 || echo 'Previous development release needs inspection'
 fi
}
if ! site/ops/restart.sh >> "$log" 2>&1;then rollback; exit 1;fi
for path in health desk static/desk.js static/desk.css api/articles robots.txt;do
 if ! curl --noproxy '*' -sfS --max-time 12 "http://127.0.0.1:4280/$path" -o /dev/null;then rollback;exit 1;fi
done
binding=$(site/ops/compose.sh port gateway 4280)
if [[ $binding != 127.0.0.1:4280 ]];then
 site/ops/compose.sh stop gateway
 echo 'Unexpected exposure' >&2;exit 98
fi
if [[ $prev == "$base/releases/"* ]];then ln -sfn "$prev" "$base/previous";fi
ln -sfn "$release" "$base/active.next"
mv -Tf "$base/active.next" "$base/current"
echo 'Private development site verified on 127.0.0.1:4280'
