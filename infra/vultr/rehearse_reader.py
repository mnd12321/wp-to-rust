"""Rehearse the private reader on a detached, temporary copy of the development stack."""

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "infra/vultr"))
import deploy
import restore_check as db
from restore_check import require
from target import TransferError, private_argv

EXTRA = (
    "infra/reader/pg_hba.conf",
    "infra/reader/pg_ident.conf",
    "infra/reader/schema.sql",
    "infra/vultr/restore_check.py",
    "infra/vultr/offline_reader.py",
    "site/src/bin/public_reader.rs",
    "site/src/bin/reader_access.sql",
    "tests/archive/reader_host.py",
    "tests/archive/https_trial.py",
    "tests/archive/https_trial.mjs",
    "tests/archive/Caddyfile.trial",
)


def envelope(release):
    # The existing deploy allowlist and only these test sources cross SSH.
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in (*EXTRA, "release.tar"):
            if name == "release.tar":
                data = release
            else:
                p = BASE / name
                require(
                    p.resolve() == p and p.is_file() and 0 < p.stat().st_size < 512_000,
                    "Missing trial code",
                )
                data = p.read_bytes()
            meta = tarfile.TarInfo(name)
            meta.mode = 0o644
            meta.size = len(data)
            tar.addfile(meta, io.BytesIO(data))
    return out.getvalue()


TRIAL = r"""
exec 9>deploy.lock
flock -n 9 || { echo 'Installer busy'; exit 93; }
test -z "${ECON_TEST_RUN-}"
test "$(df -Pk . | awk 'END {print $4}')" -gt 16777216
test "$(awk '/MemAvailable/ {print $2}' /proc/meminfo)" -gt 1750000
active=$(readlink -e current)
[[ $active =~ ^/opt/econ-rust/releases/[a-f0-9]{12}\.[A-Za-z0-9]+$ ]]
[[ $(basename "$active") = "${release:0:12}."* ]]
[[ $("$active/site/ops/compose.sh" exec -T site /app/server --build-id </dev/null) == "$release" ]]
work=$(mktemp -d /opt/econ-rust/.reader.XXXXXXXX)
cleanup(){
 cd /opt/econ-rust
 if [[ $work =~ ^/opt/econ-rust/\.reader\.[A-Za-z0-9]{8}$ && ! -L $work && -d $work ]]; then
   rm -rf --one-file-system -- "$work"
 fi
}
trap cleanup EXIT
cd "$work"
cat > code.tar
echo "$code  code.tar" | sha256sum -c --status
umask 022
tar -xf code.tar --no-same-owner
echo "$release  release.tar" | sha256sum -c --status
tar -xf release.tar --no-same-owner
mkdir -p site/dist/bin .local/cargo-cache .local/dev/build
install -m755 "$active/site/dist/bin/server" site/dist/bin/server
actual=$(docker run --rm --pull=never --network none --read-only --cap-drop=ALL \
 --security-opt=no-new-privileges --user 65534:65534 --entrypoint /server \
 -v "$work/site/dist/bin/server:/server:ro" postgres:17-bookworm --build-id)
[[ "$actual" == "$release" ]]
# Never reuse the development build directory or its package configuration.
cp -a --reflink=auto /opt/econ-rust/.local/cargo-cache/registry .local/cargo-cache/
echo "Compiling an isolated reader with the active release sources"
if ! ECON_BUILD_VM=1 ECON_RELEASE="$release" site/ops/cargo.sh build --locked --offline \
  --release --bin public_reader -j 1 >compile.log 2>&1;then
 grep -E '^error(\[[^]]+\])?:' compile.log | head -3 | cut -c1-130 || :
 exit 92
fi
umask 077
python3 -IBu tests/archive/reader_host.py "$release" "$seal"
[[ $(readlink -e /opt/econ-rust/current) == "$active" ]]
[[ $("$active/site/ops/compose.sh" exec -T site /app/server --build-id </dev/null) == "$release" ]]
echo 'Detached reader rehearsal finished without a release change'
"""


def command(code, release, seal):
    require(all(re.fullmatch(r"[0-9a-f]{64}", x) for x in (code, release, seal)), "Bad envelope")
    return f"code={code}\nrelease={release}\nseal={seal}\n" + TRIAL


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--manifest", action="store_true")
    mode.add_argument(
        "--verified", metavar="DUMP", help="Use only its verified database digest as a check"
    )
    opts = cli.parse_args()
    require(not os.environ.get("ECON_TEST_RUN") and os.geteuid() != 0, "Private workstation required")
    body = deploy.package(True)
    release = hashlib.sha256(body).hexdigest()
    data = envelope(body)
    print("Private release", release[:14], "envelope", len(data), "bytes", flush=True)
    if opts.manifest:
        print(*EXTRA, sep="\n")
        return
    dump, sha = db.verified_dump(opts.verified)
    seal, _ = db.offline_input(dump, sha)
    program = command(hashlib.sha256(data).hexdigest(), release, seal)
    result = subprocess.run(private_argv(program), cwd=BASE, input=data)
    require(result.returncode == 0, "Detached rehearsal failed")


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required")
    try:
        main()
    except TransferError as error:
        sys.exit(str(error))
