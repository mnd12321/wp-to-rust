"""Only the pinned private target or an explicitly disposable local Compose project."""

from contextlib import contextmanager
import gzip
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
DIR = BASE / ".local/dev/transfer"
GUARD = """set -euo pipefail
umask 077
[[ $(hostname -s) = econ-rust && $(id -u) = 0 && ! -e /var/www/econmingle.com ]] || exit 91
cd /opt/econ-rust
grep -qx econ-rust-private-v1 .dev-identity
"""


class TransferError(Exception):
    pass


def checked_catalog():
    stamp = json.loads((DIR / "metadata.json").read_text())["catalog"]
    if not re.fullmatch("[0-9a-f]{64}", stamp):
        raise TransferError("Catalog ID invalid")
    file = DIR / ("catalog-" + stamp + ".sqlite")
    if file.resolve() != file or not file.is_file():
        raise TransferError("Catalog not found")
    with file.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != stamp:
            raise TransferError("Catalog has changed")
    return file, stamp


def private_argv(program):
    if os.environ.get("ECON_TEST_RUN"):
        raise TransferError("Do not mix private and temporary projects")
    return [
        str(BASE / "infra/vultr/ssh.sh"),
        "econ-rust",
        shlex.join(["sudo", "-n", "bash", "-c", GUARD + program]),
    ]


def stage_catalog():
    """Copy a verified, non-serving catalog as an immutable private release input."""
    file, stamp = checked_catalog()
    script = """
root=/opt/econ-rust/imports
install -d -m 0700 "$root"
cd "$root"
tmp=$(mktemp .plan.XXXXXXXX)
trap 'rm -f -- "$tmp"' EXIT
cat > "$tmp"
echo "STAMP  $tmp" | sha256sum -c --status
dest="STAMP.sqlite"
if [[ -e "$dest" ]];then cmp -s "$tmp" "$dest" || exit 9;else ln "$tmp" "$dest";fi
chmod 0600 "$dest"
python3 -I - "$dest" <<'VERIFY'
import sqlite3,sys
db=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro&immutable=1",uri=True)
db.execute('PRAGMA trusted_schema=OFF')
if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise SystemExit(1)
print(*db.execute('SELECT count(*),sum(bytes),count(digest) FROM files').fetchone())
VERIFY
""".replace("STAMP", stamp)
    with file.open("rb") as src:
        stored = subprocess.run(
            private_argv(script),
            stdin=src,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=300,
        )
    data = json.loads((DIR / "metadata.json").read_text())["report"]
    if stored.returncode or list(map(int, stored.stdout.split())) != [
        data[k] for k in ("files", "bytes", "hashes")
    ]:
        raise TransferError("Destination failed the catalog cross-check")
    print(
        "Catalog verified on private target:",
        stamp[:12],
        data["files"],
        "image paths. No URLs activated.",
    )


class Target:
    def __init__(self, name):
        if name == "disposable":
            if (
                not re.fullmatch("[0-9]+", os.environ.get("ECON_TEST_RUN", ""))
                or os.environ.get("ECON_INTEGRATION_TEST") != "disposable"
            ):
                raise TransferError("A disposable project is required")
        elif name != "vultr":
            raise TransferError("Unrecognized destination")
        self.name = name

    def command(self, args):
        if self.name == "vultr":
            return private_argv("cd current\nexec " + shlex.join(args))
        return args

    def sql(self, sql):
        body = sql.encode()
        argv = ["site/ops/psql.sh", "-qAt"]
        if self.name == "vultr" and len(body) > 65536:
            # A validated SQL template contains only hex-encoded JSON rows. Never
            # interpolate this data into the command line or a remote script.
            body = gzip.compress(body, compresslevel=3, mtime=0)
            argv = ["bash", "-ec", "set -o pipefail; gzip -dc | site/ops/psql.sh -qAt"]
        p = subprocess.run(
            self.command(argv),
            cwd=BASE,
            input=body,
            capture_output=True,
            timeout=180,
        )
        if p.returncode:
            # Don't echo database details, paths, connection config or user content.
            raise TransferError("Target rejected the transaction. No partial route update allowed.")
        return p.stdout.decode().strip()

    @contextmanager
    def stream(self):
        args = self.command(
            ["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--stage-media"]
        )
        with subprocess.Popen(
            args, cwd=BASE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as p:
            try:
                yield p.stdin
                p.stdin.close()
                if p.wait(timeout=180) != 0 or p.stdout.readline().strip() != b"objects verified":
                    raise TransferError("Destination rejected the object stream")
            finally:
                if p.poll() is None:
                    p.kill()


if __name__ == "__main__":
    if sys.argv[1:] != ["stage-catalog", "vultr"]:
        raise SystemExit("Use stage-catalog vultr")
    try:
        stage_catalog()
    except TransferError as exc:
        sys.exit(str(exc))
