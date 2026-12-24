"""VM side of the private, read-only rehearsal. Started by rehearse_reader.py only."""

import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/archive"))
import https_trial as test
from https_trial import db, read, require
from target import TransferError

HOME = Path("/opt/econ-rust")
PHOTOS = [*db.COMPOSE, "exec", "-T", "site", "bash", "-ec", db.READ]
SNAPSHOT = [
    *db.COMPOSE,
    "exec",
    "-T",
    "--user",
    "postgres",
    "db",
    "pg_dump",
    "-Fc",
    "-U",
    "postgres",
    "-d",
    "econdev",
    *["--exclude-table-data=public." + t for t in sorted(db.EMPTY)],
]
IDENTITY = [*db.COMPOSE, "exec", "-T", "site", "/app/server", "--build-id"]


def check_root(path, release):
    require(
        path.parent == HOME
        and re.fullmatch(r"\.reader\.[A-Za-z0-9]{8}", path.name)
        and path == ROOT == Path.cwd().resolve()
        and path.stat().st_mode & 0o077 == 0
        and os.geteuid() == 0
        and not os.environ.get("ECON_TEST_RUN")
        and os.uname().nodename.split(".")[0] == "econ-rust"
        and re.fullmatch("[a-f0-9]{64}", release)
        and (HOME / ".dev-identity").read_text().strip() == "econ-rust-private-v1",
        "A fresh private reader workspace is required",
    )


class Source:
    """The active development project only answers these three fixed commands."""

    def __init__(self, release):
        require(
            release.parent == HOME / "releases"
            and re.fullmatch("[0-9a-f]{12}[.][A-Za-z0-9]+", release.name),
            "Unexpected source directory",
        )
        self.base = release

    def command(self, args):
        require(args in (IDENTITY, PHOTOS, SNAPSHOT), "Not a read-only rehearsal operation")
        return [str(self.base / args[0]), *args[1:]]

    def matches(self, release):
        return (
            (HOME / "current").resolve() == self.base
            and self.base.name.startswith(release[:12] + ".")
            and db.run(self.command(IDENTITY)).decode().strip() == release
        )

    def snapshot(self):
        db.OBJECTS.mkdir(parents=True, mode=0o700)
        path = db.DIR / "private.dump"
        with path.open("xb") as data:
            result = subprocess.run(
                self.command(SNAPSHOT),
                stdin=subprocess.DEVNULL,
                stdout=data,
                stderr=subprocess.DEVNULL,
                timeout=300,
            )
        require(result.returncode == 0 and path.stat().st_size > 0, "Could not take rehearsal snapshot")
        return path


def samples(sql):
    candidates = sql("""WITH ranked AS (
        SELECT r.object_key,o.sha256,o.byte_count,
         row_number() OVER (PARTITION BY r.mime,position('%' in r.path)>0 ORDER BY o.byte_count DESC,r.path_hash) pos
        FROM wp_image_routes r JOIN media_objects o USING(object_key)
        WHERE right(o.object_key,3)='-wp' AND r.action='keep' AND o.byte_count BETWEEN 4096 AND 5000000
         AND r.mime IN ('image/jpeg','image/png','image/webp'))
        SELECT DISTINCT object_key,sha256,byte_count FROM ranked WHERE pos=1""")
    items = list(db.read_rows(candidates))
    require(
        2 <= len(items) <= 6 and all(k == digest + "-wp" for k, _, digest, _ in items),
        "Invalid media sample",
    )
    return test.sample_assets(sql, items)


def replica(source, seal):
    dump = source.snapshot()
    with db.empty_database() as env:

        def sql(statement):
            return db.run(["site/ops/psql.sh", "-qAt"], env, statement.encode()).decode().strip()

        db.restore_database(env, dump, sql)
        dump.unlink()
        tables = set(sql(db.INVENTORY_SQL).splitlines())
        db.validate_exclusions(sql, tables)
        require(db.db_digest(sql, tables) == seal, "Backup is not current")
        db.require_isolation(sql)
        count = int(sql("SELECT count(*) FROM published"))
        require(
            count > 0 and sql("SELECT count(*) FROM wp_offloaded") == "0",
            "Reconcile storage before rehearsal",
        )
        selected, images = samples(sql)
        db.archive_files(source, selected)
        filtered = read.scrubbed(env, sql)
        db.require_isolation(sql)
        print(
            "Private database matched",
            len(db.scope(tables)),
            "tables",
            count,
            "articles and",
            len(images),
            "local samples",
            flush=True,
        )
    return count, selected, images, filtered


def run(release, seal):
    check_root(ROOT, release)
    require(re.fullmatch("[0-9a-f]{64}", seal), "Missing recovery receipt")
    source = Source((HOME / "current").resolve())
    require(source.matches(release), "Release changed")
    db.run(["docker", "image", "inspect", "--format", "{{.Id}}", test.PORTABLE])
    start = monotonic()
    count, selected, images, filtered = replica(source, seal)
    with db.empty_database() as env:
        sql = read.read_only(env, filtered)
        del filtered
        require(int(sql("SELECT count(*) FROM published")) == count, "Replica count")
        db.restore_files(env, selected)
        print("Detached reader copy ready in", round(monotonic() - start), "s", flush=True)
        test.trial(env, sql, images, projected=True, portable=True)
        test.story_trial(env, sql, portable=True)
        require(sql("SELECT count(*) FROM staff_accounts") == "0", "Unexpected login data")
    require(source.matches(release), "Private release changed")
    print("HTTPS and article rehearsal complete, elapsed", round(monotonic() - start), "s", flush=True)


def stop(*_):
    raise SystemExit("Private rehearsal interrupted")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        sys.exit("Use the local rehearsal wrapper")
    os.umask(0o077)
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        run(*sys.argv[1:])
    except TransferError as error:
        sys.exit(str(error))
