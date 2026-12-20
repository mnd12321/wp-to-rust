"""Mirror immutable media missing from a sealed private development backup.
The authoritative file list comes from the verified dump, never the network.
Each chunk is raw, byte-concatenated data. Its boundaries, order and hashes
are deterministic. No remote archive or path is extracted locally.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_check as db
from restore_check import require

MIB = 1024**2
PACKS = db.DIR / "library-v1"
READ = r"""set -euo pipefail
cd /media
[[ -d wp && ! -L wp ]] || exit 75
files=()
while IFS= read -r file; do
 [[ $file =~ ^wp/[0-9a-f]{2}/[0-9a-f]{64}-wp$ && -f $file && ! -L $file && ! -L ${file%/*} ]] || exit 76
 files+=("$file")
 (( ${#files[@]} <= 1024 )) || exit 77
done
(( ${#files[@]} )) && exec cat -- "${files[@]}"
"""


def validate(row):
    key, name, digest, size = row
    require(
        key == digest + "-wp"
        and name == f"wp/{digest[:2]}/{key}"
        and len(digest) == 64
        and not set(digest).difference("0123456789abcdef")
        and 0 < size <= 64 * MIB,
        "Invalid archive reference",
    )


def remaining(inventory, saved):
    covered = {r[0]: r for r in saved}
    require(len(covered) == len(saved), "Repeated receipt")
    seen = set()
    todo = []
    for row in inventory:
        key = row[0]
        require(key not in seen, "Repeated object")
        seen.add(key)
        if key in covered:
            require(covered.pop(key) == row, "Mismatched saved file")
        else:
            validate(row)
            todo.append(row)
    require(not covered, "Receipt outside restored registry")
    return sorted(todo)


def groups(rows, limit=96 * MIB, count=1024):
    batch = []
    total = 0
    for row in rows:
        if batch and (total + row[3] > limit or len(batch) >= count):
            yield batch
            batch = []
            total = 0
        batch.append(row)
        total += row[3]
    if batch:
        yield batch


def pack_path(root, rows):
    name = hashlib.sha256(db.inventory_text(rows).encode("ascii")).hexdigest()
    return root / (name + ".pack")


def scan(path, rows, stage=None):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077 == 0,
        "Missing or unsafe pack",
    )
    with path.open("rb") as stream:
        for row in rows:
            validate(row)
            _, name, digest, size = row
            data = stream.read(size)
            require(
                len(data) == size and hashlib.sha256(data).hexdigest() == digest, "Damaged media pack"
            )
            if stage is not None:
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as out:
                    os.fchmod(out.fileno(), 0o600)
                    out.write(data)
        require(not stream.read(1), "Excess bytes in pack")
    if stage is not None:
        for _, name, digest, size in rows:
            dest = stage / name
            require(
                db.sha(dest) == digest and dest.stat().st_size == size, "Failed recovery verification"
            )


def obtain(root, rows, fetch):
    require(
        rows and rows == sorted(rows) and len({r[0] for r in rows}) == len(rows), "Invalid pack order"
    )
    for row in rows:
        validate(row)
    target = pack_path(root, rows)
    if target.exists() or target.is_symlink():
        scan(target, rows)
        return target
    require(fetch is not None, "Offline pack missing")
    with tempfile.NamedTemporaryFile(dir=root) as tmp:
        fetch(rows, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
        scan(Path(tmp.name), rows)
        os.link(tmp.name, target)
    fd = os.open(root, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return target


def recover(pack, rows, root):
    with tempfile.TemporaryDirectory(dir=root) as stage:
        scan(pack, rows, Path(stage))


def fetch_batch(rows, out):
    command = db.Target("vultr").command([*db.COMPOSE, "exec", "-T", "site", "bash", "-ec", READ])
    data = "".join(r[1] + "\n" for r in rows).encode("ascii")
    result = subprocess.run(
        command, cwd=db.BASE, input=data, stdout=out, stderr=subprocess.DEVNULL, timeout=600
    )
    require(result.returncode == 0, "Private read failed")


def index(label):
    dump, digest = db.verified_dump(label)
    receipt, saved = db.offline_input(dump, digest)
    with db.empty_database() as env:

        def sql(statement):
            return db.run(["site/ops/psql.sh", "-qAt"], env, statement.encode()).decode().strip()

        db.restore_database(env, dump, sql)
        found = set(sql(db.INVENTORY_SQL).splitlines())
        db.validate_exclusions(sql, found)
        require(db.db_digest(sql, found) == receipt, "Different backup data")
        require(
            sql("SELECT count(*) FROM wp_offloaded") == "0",
            "External media need independent verification",
        )
        require(
            sql("SELECT count(*) FROM pg_constraint WHERE NOT convalidated") == "0",
            "Unvalidated constraint",
        )
        statics = sql("SELECT count(*) FROM wp_static_responses")
        routes = sql("SELECT count(*) FROM wp_image_routes")
        rows = db.read_rows(sql("SELECT object_key,sha256,byte_count FROM media_objects"))
        missing = remaining(rows, saved)
        db.require_isolation(sql)
        db.verify_files(saved)
        db.restore_files(env, saved)
        print(
            "Restored database, static responses, image routes and saved objects",
            statics,
            routes,
            len(saved),
            flush=True,
        )
    return missing


def sample(rows):
    picked = []
    total = 0
    for row in rows[:: max(1, len(rows) // 256)]:
        if total + row[3] <= 16 * MIB:
            picked.append(row)
            total += row[3]
    require(picked, "No sample within byte limit")
    return picked


def private(root):
    require(
        root.is_dir() and root.resolve() == root and not (root.stat().st_mode & 0o077),
        "Private directory required",
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dump", required=True)
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--sample", action="store_true", help="Temporary private sample, at most 16 MiB")
    modes.add_argument(
        "--copy-all",
        action="store_true",
        help="Copy missing original objects from the new private destination",
    )
    modes.add_argument(
        "--offline", action="store_true", help="Restore every batch from local disk, without SSH"
    )
    args = p.parse_args()
    os.umask(0o077)
    require(not os.environ.get("ECON_TEST_RUN"), "Use the private workstation")
    private(db.DIR)
    private(db.OBJECTS)
    start = monotonic()
    rows = index(args.dump)
    print("Uncovered by the initial receipt", len(rows), sum(r[3] for r in rows), "bytes", flush=True)
    if args.sample:
        rows = sample(rows)
    elif args.copy_all:
        PACKS.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=db.DIR) if args.sample else nullcontext(PACKS) as path:
        root = Path(path)
        private(root)
        batches = list(groups(rows))
        missing = sum(r[3] for b in batches if not pack_path(root, b).exists() for r in b)
        require(shutil.disk_usage(root).free > missing + 2 * 96 * MIB, "Insufficient private space")
        verified = 0
        for i, b in enumerate(batches, 1):
            pack = obtain(root, b, None if args.offline else fetch_batch)
            recover(pack, b, root)
            verified += len(b)
            if i % 10 == 0 or i == len(batches):
                print(
                    "Restored",
                    i,
                    "of",
                    len(batches),
                    "packs. Verified",
                    verified,
                    "objects in",
                    round(monotonic() - start),
                    "s",
                    flush=True,
                )
        require(verified == len(rows), "Incomplete restore")
        print(
            "Temporary sample OK" if args.sample else "All registered media recovered",
            verified,
            sum(r[3] for r in rows),
            "bytes",
            flush=True,
        )


if __name__ == "__main__":
    try:
        main()
    except db.TransferError as e:
        sys.exit(str(e))
    except Exception as e:
        sys.exit("Library recovery stopped safely. " + type(e).__name__)
