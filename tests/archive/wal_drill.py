"""PostgreSQL 17 recovery drill with synthetic records only. No host paths or ports."""

import hashlib
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

sys.path.insert(0, str(Path(__file__).resolve().parent))
from recovery_drill import LATER, SEED
from recovery_drill import recovery as db

require = db.require
TransferError = db.TransferError


def assert_cutoff(observation):
    require(
        observation == "t|paused|t|t",
        "Recovery must be paused, read-only and isolated at the requested marker",
    )


def high_water(before, after):
    require(
        before.keys() == after.keys()
        and before
        and all(type(n) is int and n >= before[k] for k, n in after.items()),
        "Recovered sequence could issue an old number",
    )
    return {k: after[k] - n for k, n in before.items()}


def docker(*args, data=None):
    call = subprocess.run(
        ["docker", *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90
    )
    if call.returncode:
        raise TransferError(
            "Disposable recovery step failed: " + call.stderr.decode(errors="replace").strip()[-390:]
        )
    return call.stdout.decode().strip()


class Cluster:
    def __init__(self, id):
        self.id = id

    def exec(self, *args, data=None):
        return docker("exec", "-i", self.id, *args, data=data)

    def write(self, path, data):
        self.exec("sh", "-ec", 'umask 077;cat > "$1"', "write", path, data=data)

    def sql(self, statement):
        return self.exec(
            "psql",
            "-X",
            "-qAt",
            "--no-password",
            "-v",
            "ON_ERROR_STOP=1",
            "-h",
            "/tmp",
            "-U",
            "postgres",
            "-d",
            "econdev",
            data=statement.encode(),
        )

    def start(self, path):
        try:
            self.exec("pg_ctl", "start", "-w", "-t", "30", "-D", path, "-l", path + ".log")
        except TransferError:
            print(self.exec("tail", "-6", path + ".log"), file=sys.stderr)
            raise

    def stop(self, path):
        self.exec("pg_ctl", "stop", "-m", "fast", "-w", "-D", path)

    def configuration(self, folder, text):
        self.write(
            folder + "/postgresql.auto.conf",
            (
                """
listen_addresses=''
unix_socket_directories='/tmp'
unix_socket_permissions=0700
max_connections=25
shared_buffers='48MB'
wal_level=replica
hot_standby=on
"""
                + text
            ).encode(),
        )


@contextmanager
def isolated():
    # No host mounts, no inherited shell environment, no routing to any other service.
    id = docker(
        "run",
        "--rm",
        "--detach",
        "--network=none",
        "--read-only",
        "--pull=never",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=1152m",
        "--user=postgres",
        "--tmpfs=/tmp:rw,mode=1777,nosuid,nodev,noexec,size=832m",
        "--entrypoint=sleep",
        "postgres:17-bookworm",
        "360",
    )
    require(re.fullmatch("[a-f0-9]{64}", id), "Missing disposable container ID")
    try:
        yield Cluster(id)
    finally:
        docker("rm", "-f", id)


SOURCE = "/tmp/source"
BASE = "/tmp/base"
REPLAY = "/tmp/reader"
WAL = "/tmp/archive"


def record_asset(c, n):
    body = f"immutable editorial object including version {n}\n".encode()
    digest = hashlib.sha256(body).hexdigest()
    key = digest + "-full"
    c.write("/tmp/object-backup/" + key, body)
    c.sql(f"""BEGIN;
    INSERT INTO media_objects VALUES('{key}','{digest}',{len(body)});
    INSERT INTO media(filename,digest,path,thumb,mime,width,height,alt)
      VALUES('mock{n}.png','{digest}','/wp-content/uploads/2026/01/mock{n}.png',
      '/wp-content/uploads/2026/01/mock{n}.png','image/png',1,1,'Synthetic object {n}');
    COMMIT;""")
    return key


def prepare(c):
    c.exec("mkdir", "-m", "700", WAL, "/tmp/object-backup")
    c.exec(
        "initdb",
        "-D",
        SOURCE,
        "-E",
        "UTF8",
        "--locale=C.UTF-8",
        "--auth-local=trust",
        "--auth-host=reject",
        "--wal-segsize=4",
    )
    c.configuration(
        SOURCE,
        """
archive_mode=on
archive_command='if test -f /tmp/archive/%f; then cmp -s %p /tmp/archive/%f; else cp %p /tmp/archive/%f.tmp && mv /tmp/archive/%f.tmp /tmp/archive/%f; fi'
""",
    )
    c.start(SOURCE)
    c.exec("createdb", "-h", "/tmp", "-U", "postgres", "econdev")
    migrations = sorted((db.BASE / "site/migrations").glob("[0-9]*.sql"))
    require(migrations and all(not p.is_symlink() for p in migrations), "Unexpected schema input")
    c.sql("\n".join(p.read_text() for p in migrations))
    c.sql("ALTER ROLE newsroom NOLOGIN;\n" + SEED)
    first = record_asset(c, 1)
    db.require_isolation(c.sql)
    require(db.boundaries(c.sql)["scheduled"] == 1, "Expected one scheduled item")
    c.exec("pg_basebackup", "-D", BASE, "-X", "none", "-c", "fast", "-h", "/tmp", "-U", "postgres", "-w")
    print(
        "Physical backup before publication, cancellation, revocation, new comment, delivery and media",
        flush=True,
    )
    c.sql(LATER)
    c.sql(
        "INSERT INTO paths(path,article_id,active) SELECT live_path,id,true FROM articles WHERE live IS NOT NULL"
    )
    second = record_asset(c, 2)
    # Physical backups would also copy credentials. Include only fake records, revoke
    # them before the recovery target and never permit a CMS connection in the lab.
    c.sql(
        "BEGIN; DELETE FROM ability_keys; DELETE FROM automation_keys; DELETE FROM staff_invites; COMMIT;"
    )
    return [first, second]


def state(c):
    tables = set(c.sql(db.INVENTORY_SQL).splitlines())
    db.require_isolation(c.sql)
    db.validate_exclusions(c.sql, tables)
    records = c.sql(db.fingerprints(db.scope(tables)))
    seq = dict()
    for row in c.sql(
        "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY 1"
    ).splitlines():
        require(re.fullmatch("[a-z][a-z0-9_]*", row), "Unexpected sequence")
        seq[row] = int(c.sql(f"SELECT last_value+is_called::int FROM {row}"))
    require({"content_id", "comment_id"} <= seq.keys(), "Missing sequence")
    marker = db.boundaries(c.sql)
    require(
        marker["scheduled"] == marker["pending"] == marker["accounts"] == 0 and marker["published"] == 1,
        "Stale rights or pending work",
    )
    require(
        c.sql(
            "SELECT (SELECT count(*) FROM media),(SELECT count(*) FROM delivery_attempts),(SELECT count(*) FROM reader_comments),(SELECT count(*) FROM paths)"
        )
        == "2|1|2|1",
        "Lost post-backup changes",
    )
    return records, seq


def checkpoint(c):
    # The later transaction must not reach the restore, even if its WAL is archived.
    cutoff = c.sql("SELECT pg_create_restore_point('editorial_frozen')")
    require(re.fullmatch(r"[0-9A-F]+/[0-9A-F]+", cutoff), "No named restore point")
    c.sql("BEGIN; UPDATE staff_accounts SET active=true; INSERT INTO articles DEFAULT VALUES; COMMIT;")
    segment = c.sql("SELECT pg_walfile_name(pg_current_wal_insert_lsn())")
    require(re.fullmatch("[0-9A-F]{24}", segment), "Missing WAL segment")
    c.sql("SELECT pg_switch_wal()")
    c.exec(
        "sh",
        "-ec",
        'for n in $(seq 1 100); do if test -s "$1"; then exit 0; fi; sleep 0.1; done; exit 1',
        "wait",
        WAL + "/" + segment,
    )
    c.stop(SOURCE)
    c.exec("mkdir", "/tmp/no-wal")
    try:
        c.exec("pg_verifybackup", "--wal-directory", "/tmp/no-wal", BASE)
    except TransferError as exc:
        require("wal" in str(exc).lower(), "Unrelated base verification failure")
    else:
        raise TransferError("Accepted backup without required WAL")
    c.exec("pg_verifybackup", "--wal-directory", WAL, BASE)
    print("Verification rejected missing WAL and accepted complete archive", flush=True)
    return cutoff


def same_file(c, path, size, digest):
    return c.exec("stat", "-c", "%s", path) == size and c.exec("sha256sum", path).split()[0] == digest


def recover(c, lsn, prior, files, attempt):
    now = monotonic()
    path = REPLAY + str(attempt)
    c.exec("cp", "-a", BASE, path)
    c.configuration(
        path,
        """
archive_mode=off
restore_command='cp /tmp/archive/%f %p'
recovery_target_name='editorial_frozen'
recovery_target_action=pause
""",
    )
    c.write(path + "/recovery.signal", b"")
    c.start(path)
    for _ in range(60):
        if c.sql("SELECT pg_get_wal_replay_pause_state()") == "paused":
            break
        sleep(0.1)
    assert_cutoff(
        c.sql(
            f"SELECT pg_is_in_recovery(),pg_get_wal_replay_pause_state(),current_setting('transaction_read_only')='on',pg_last_wal_replay_lsn()='{lsn}'::pg_lsn"
        )
    )
    observed, seq = state(c)
    require(observed == prior[0], "Lost or repeated committed records")
    gaps = high_water(prior[1], seq)
    rows = c.sql(db.EDITOR).splitlines()
    require({line.split("|")[0] for line in rows} == set(files), "Recovery media inventory mismatch")
    for record in rows:
        name, digest, size = record.split("|")
        origin = "/tmp/object-backup/" + name
        dest = "/tmp/recovered-" + str(attempt) + "-" + name
        c.write(dest, b"x" * int(size))
        require(not same_file(c, dest, size, digest), "Same-size corruption went undetected")
        c.exec("cp", origin, dest)
        require(same_file(c, dest, size, digest), "Missing or damaged object")
    print(
        "Verified paused replay",
        attempt,
        "tables",
        len(observed.splitlines()),
        "objects",
        len(rows),
        "sequence gaps",
        sum(gaps.values()),
        "seconds",
        round(monotonic() - now, 2),
        flush=True,
    )
    c.stop(path)


def main():
    if not __debug__ or len(sys.argv) != 1:
        sys.exit("Run without flags")
    start = monotonic()
    with isolated() as c:
        files = prepare(c)
        prior = state(c)
        cutoff = checkpoint(c)
        for attempt in (1, 2):
            recover(c, cutoff, prior, files, attempt)
    print(
        "Two isolated restores without dispatch or CMS login OK",
        round(monotonic() - start, 1),
        "seconds",
    )


if __name__ == "__main__":
    main()
