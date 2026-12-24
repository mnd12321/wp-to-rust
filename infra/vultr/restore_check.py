"""Back up the pinned private destination, then restore in a new offline disposable project.

Editor media and registered video are mirrored. --include-candidates adds a restore
of the archive review subset. --offline verifies a saved set without using SSH.
A full independent image backup is still required.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from target import Target, TransferError

DIR = BASE / ".local/dev/db-backups"
OBJECTS = DIR / "objects"
COMPOSE = ["site/ops/compose.sh"]
# Compare every application table. Decline new or unknown tables until the
# recovery plan states whether to preserve their rows or require an empty table.
TABLES = (
    "articles",
    "versions",
    "paths",
    "events",
    "requests",
    "media",
    "media_variants",
    "wp_imports",
    "wp_blocks",
    "wp_sitemap_images",
    "reader_authors",
    "reader_tags",
    "info_pages",
    "info_location",
    "channel_config",
)
OPTIONAL = (
    "reader_index",
    "desk_heads",
    "wp_reconciliation",
    "wp_search_reference",
    "wp_videos",
    "video_files",
    "reader_comments",
    "comment_actions",
    "attachment_discussions",
    "discussion_settings",
    "staff_control",
    "staff_accounts",
    "staff_keys",
    "staff_audit",
    "article_owners",
    "media_owners",
    "version_actors",
    "live_assets",
    "wp_static_responses",
    "wp_review_issues",
    "review_actions",
    "wp_figure_blocks",
    "wp_recovered",
    "inquiries",
    "inquiry_events",
    "inquiry_mailbox",
    "automation_terms",
    "automation_sources",
    "automation_jobs",
    "automation_photos",
    "automation_history",
    "automation_results",
    "publisher_identity",
    "distribution_changes",
    "delivery_changes",
    "delivery_jobs",
    "delivery_intents",
    "delivery_attempts",
    "delivery_retries",
    "reader_freshness",
    "reader_redirects",
    "redirect_history",
    "media_objects",
    "wp_image_routes",
    "wp_image_owners",
    "wp_offloaded",
    "picture_sources",
    "ability_receipts",
    "stock_versions",
    "stock_names",
    "wp_append_receipts",
)


INVENTORY_SQL = "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
EMPTY = {"staff_invites", "automation_keys", "ability_keys"}


def scope(found):
    require(set(TABLES) <= found, "Missing required tables")
    require(found <= set(TABLES + OPTIONAL) | EMPTY, "Unreviewed public table in recovery scope")
    return TABLES + tuple(name for name in OPTIONAL if name in found)


def db_digest(sql, found):
    tables = scope(found)
    # Sequence advancement is not transactional. Check all sequences, including
    # setval(..., false), which pg_sequences.last_value alone cannot distinguish.
    sequences = sql("""SELECT sequencename FROM pg_sequences WHERE schemaname='public'
                         ORDER BY sequencename COLLATE "C" """).splitlines()
    require(
        "content_id" in sequences and all(re.fullmatch("[a-z][a-z0-9_]*", s) for s in sequences),
        "Unexpected sequence inventory",
    )
    marks = "\n".join(
        f"""SELECT 'seq-{name}',last_value,is_called,
                   (SELECT increment_by FROM pg_sequences WHERE schemaname='public' AND sequencename='{name}')
                   FROM public."{name}";"""
        for name in sequences
    )
    result = sql(
        "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
        + fingerprints(tables)
        + "\n"
        + marks
        + "\nCOMMIT;"
    )
    names = sorted(line.split("|", 1)[0] for line in result.splitlines())
    require(
        names == sorted([*tables, *("seq-" + s for s in sequences)]), "Incomplete database comparison"
    )
    return hashlib.sha256(("\n".join(sorted(found)) + "\n" + result).encode()).hexdigest()


def boundaries(sql):
    # These counts and irreversible comparisons are diagnostics. They never grant
    # permission to unlock an old snapshot or to resend its queued work.
    query = """BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SET LOCAL TIME ZONE 'UTC';
    SELECT json_build_object(
       'content',(SELECT last_value+is_called::int FROM content_id),
       'comments',(SELECT last_value+is_called::int FROM comment_id),
       'published',(SELECT count(*) FROM published),
       'scheduled',(SELECT count(*) FROM articles WHERE planned IS NOT NULL),
       'accounts',(SELECT count(*) FROM staff_accounts WHERE active),
       'pending',(SELECT count(*) FROM delivery_jobs WHERE state<>'captured'),
       'routes',(SELECT encode(sha256(convert_to(coalesce(json_agg(json_build_array(id,path,live)
                   ORDER BY id)::text,'[]'),'UTF8')),'hex') FROM published),
       'plans',(SELECT encode(sha256(convert_to(coalesce(json_agg(json_build_array(id,planned,due,permission_hold)
                   ORDER BY id)::text,'[]'),'UTF8')),'hex') FROM articles WHERE planned IS NOT NULL),
       'permissions',(SELECT encode(sha256(convert_to(coalesce(json_agg(json_build_array(id,role,epoch,active,own_only,may_delete)
                   ORDER BY id)::text,'[]'),'UTF8')),'hex') FROM staff_accounts),
       'dispatch',(SELECT encode(sha256(convert_to(coalesce(json_agg(json_build_array(id,generation,change_id,state,attempts)
                   ORDER BY id)::text,'[]'),'UTF8')),'hex') FROM delivery_jobs)
    ); COMMIT;"""
    return json.loads(sql(query))


def drift(restored, current):
    return sorted(k for k in set(restored) | set(current) if restored.get(k) != current.get(k))


def require_isolation(sql):
    require(
        sql("""SELECT NOT rolcanlogin AND NOT rolsuper AND NOT rolcreaterole
            AND current_setting('listen_addresses')='' AND current_database()='econdev'
            AND NOT EXISTS(SELECT FROM pg_stat_activity WHERE usename='newsroom')
            FROM pg_roles WHERE rolname='newsroom'""")
        == "t",
        "Do not start the CMS or any workers during a restore",
    )


def validate_exclusions(sql, found):
    for table in sorted(EMPTY & found):
        require(sql(f"SELECT count(*) FROM {table}") == "0", "Credential or invite data restored")


def verified_dump(label):
    require(re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{12}\.dump", label), "Unexpected archive name")
    dump = DIR / label
    digest = sha(dump)
    require(digest.startswith(dump.stem.split("-")[-1]), "Invalid archive")
    return dump, digest


def inventory_text(rows):
    return "\n".join(f"{key}|{digest}|{size}" for key, _, digest, size in sorted(rows))


def seal(dump, digest, summary, rows):
    proof = dict(version=1, dump=digest, database=summary, objects=inventory_text(rows))
    proof["inventoryDigest"] = hashlib.sha256(proof["objects"].encode()).hexdigest()
    with tempfile.NamedTemporaryFile(dir=DIR, mode="w") as file:
        json.dump(proof, file)
        file.flush()
        os.fsync(file.fileno())
        os.link(file.name, dump.with_suffix(".verified.json"))
    fd = os.open(DIR, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def offline_input(dump, digest):
    path = dump.with_suffix(".verified.json")
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077 == 0,
        "No private recovery receipt",
    )
    require(path.stat().st_size <= 16 * 1024 * 1024, "Oversized recovery receipt")
    proof = json.loads(path.read_bytes())
    require(
        proof["version"] == 1
        and proof["dump"] == digest
        and re.fullmatch("[0-9a-f]{64}", proof["database"]),
        "Unmatched recovery receipt",
    )
    require(
        hashlib.sha256(proof["objects"].encode()).hexdigest() == proof["inventoryDigest"],
        "Damaged media inventory",
    )
    rows = list(read_rows(proof["objects"]))
    require(rows and len({r[0] for r in rows}) == len(rows), "Missing or repeated backup objects")
    return proof["database"], rows


def verify_registered(sql, rows, required):
    # Keys have already been restricted to lowercase hex plus a fixed suffix.
    require(set(required) <= set(rows), "Recovery receipt omits an editorial resource")
    for pos in range(0, len(rows), 500):
        block = rows[pos : pos + 500]
        keys = ",".join("'" + r[0] + "'" for r in block)
        actual = sql(
            "SELECT object_key,sha256,byte_count FROM media_objects WHERE object_key IN (" + keys + ")"
        )
        require(
            set(read_rows(actual)) == set(block), "Media receipt does not match the restored registry"
        )


def fingerprints(tables):
    return "SET TIME ZONE 'UTC';\n" + "\n".join(
        f"""SELECT '{name}',count(*),encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE "C"),''),'UTF8')),'hex')
      FROM (SELECT encode(sha256(convert_to(row_to_json(t)::text,'UTF8')),'hex') AS h FROM {name} t) q;"""
        for name in tables
    )


EDITOR = """SELECT object_key,sha256,byte_count FROM media_objects
 WHERE right(object_key,3)<>'-wp'"""
READ = r"""set -euo pipefail
cd /media
while read -r f; do
 [[ $f =~ ^[0-9a-f]{64}-(full|thumb)$ || $f =~ ^wp/[0-9a-f]{2}/[0-9a-f]{64}-wp$ ]] || exit 6
 [[ -f $f && ! -L $f && $(realpath -- "$f") = "/media/$f" ]] || exit 7
 cat -- "$f"
done
"""


def require(ok, why):
    if not ok:
        raise TransferError(why)


def run(args, env=None, data=None, src=None, timeout=600):
    p = subprocess.run(
        args,
        cwd=BASE,
        env=env,
        input=data,
        stdin=src,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    )
    require(
        p.returncode == 0,
        "Restore step failed: "
        + Path(args[0]).name
        + " "
        + (args[1] if len(args) > 1 and len(args[1]) < 30 else ""),
    )
    return p.stdout


def sha(path):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o077 == 0,
        "Private regular files required",
    )
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def empty_database():
    ident = str(10**10 + secrets.randbelow(10**10))
    env = dict(
        os.environ, ECON_TEST_RUN=ident, ECON_LOOP_PORT="4281", ECON_INTEGRATION_TEST="disposable"
    )
    name = "econmingle-check-" + ident
    for noun in ["volume", "container", "network"]:
        cmd = ["docker", noun, "ls", "-q"]
        if noun == "container":
            cmd.append("-a")
        require(
            not run([*cmd, "--filter", "label=com.docker.compose.project=" + name]).strip(),
            "Test name in use",
        )
    try:
        run([*COMPOSE, "up", "-d", "--wait", "db"], env)
        yield env
    finally:
        require(env["ECON_TEST_RUN"] == ident and len(ident) == 11, "Test project guard failed")
        run([*COMPOSE, "down", "-v"], env)
        vault = BASE / ".local/dev/test-vault" / ident
        if vault.is_dir() and not vault.is_symlink() and not any(vault.iterdir()):
            vault.rmdir()


def read_rows(text):
    for row in text.splitlines():
        key, digest, size = row.split("|")
        require(
            re.fullmatch("[0-9a-f]{64}-(full|thumb|wp)", key)
            and re.fullmatch("[0-9a-f]{64}", digest)
            and 0 < int(size) <= 67108864,
            "Bad receipt",
        )
        name = f"wp/{key[:2]}/{key}" if key.endswith("-wp") else key
        yield key, name, digest, int(size)


def verify_files(rows):
    for key, _, digest, n in rows:
        path = OBJECTS / key
        require(sha(path) == digest and path.stat().st_size == n, "Backup content changed")


def archive_files(t, rows):
    needed = [r for r in rows if not (OBJECTS / r[0]).exists()]
    while needed:
        chunk = []
        size = 0
        while needed and size < 32 * 1024 * 1024 and len(chunk) < 256:
            item = needed.pop()
            size += item[3]
            chunk.append(item)
        source = t.command([*COMPOSE, "exec", "-T", "site", "bash", "-ec", READ])
        data = run(source, data="".join(r[1] + "\n" for r in chunk).encode())
        require(len(data) == size, "Bad media size")
        cursor = 0
        for key, _, digest, n in chunk:
            b = data[cursor : cursor + n]
            cursor += n
            require(hashlib.sha256(b).hexdigest() == digest, "Bad media checksum")
            with tempfile.NamedTemporaryFile(dir=OBJECTS) as f:
                f.write(b)
                f.flush()
                os.fsync(f.fileno())
                os.link(f.name, OBJECTS / key)
    verify_files(rows)


def restore_files(env, rows):
    run([*COMPOSE, "run", "-T", "--rm", "--no-deps", "prepare"], env)
    with tempfile.TemporaryFile(dir=DIR) as buf:
        with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for key, name, _, n in rows:
                member = tarfile.TarInfo(name)
                member.size = n
                member.mode = 0o600
                with (OBJECTS / key).open("rb") as src:
                    tar.addfile(member, src)
        buf.seek(0)
        run(
            [
                *COMPOSE,
                "run",
                "-T",
                "--rm",
                "--no-deps",
                "--user",
                "65534:65534",
                "--entrypoint",
                "tar",
                "prepare",
                "-xf",
                "-",
                "-C",
                "/media",
                "--no-same-owner",
            ],
            env,
            src=buf,
        )
    command = [
        *COMPOSE,
        "run",
        "-T",
        "--rm",
        "--no-deps",
        "--user",
        "65534:65534",
        "--entrypoint",
        "bash",
        "prepare",
        "-ec",
        "set -o pipefail;cd /media;sha256sum --check --strict --status -",
    ]
    run(command, env, "".join(f"{digest}  {name}\n" for _, name, digest, _ in rows).encode())


def restore_database(env, dump, sql):
    require(
        sql("SELECT current_database(),current_setting('listen_addresses')=''") == "econdev|t",
        "Not an isolated database",
    )
    sql("CREATE ROLE newsroom NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;")
    with dump.open("rb") as backup:
        run(
            [
                *COMPOSE,
                "exec",
                "-T",
                "--user",
                "postgres",
                "db",
                "pg_restore",
                "--exit-on-error",
                "--single-transaction",
                "-U",
                "postgres",
                "-d",
                "econdev",
            ],
            env,
            src=backup,
        )
    require_isolation(sql)


def main():
    cli = argparse.ArgumentParser()
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--include-candidates", action="store_true")
    cli.add_argument("--increment", help="Include newly verified objects from a cumulative capture")
    modes.add_argument(
        "--offline",
        metavar="VERIFIED_DUMP_NAME",
        help="Recheck a verified local set without the original server",
    )
    args = cli.parse_args()
    if args.increment:
        if not args.include_candidates:
            cli.error("--increment requires --include-candidates")
        from snapshot_diff import STAMP, date

        date(args.increment, STAMP)
    os.umask(0o077)
    require(
        not os.environ.get("ECON_TEST_RUN") and DIR.resolve() == DIR and OBJECTS.resolve() == OBJECTS,
        "Run from the private workstation",
    )
    start = monotonic()
    OBJECTS.mkdir(parents=True, exist_ok=True)
    require(
        DIR.stat().st_mode & 0o077 == 0 and OBJECTS.stat().st_mode & 0o077 == 0, "Unsafe permissions"
    )
    offline = args.offline is not None
    if offline:
        dump, digest = verified_dump(args.offline)
        summary, saved = offline_input(dump, digest)
        print("Independent recovery from private disk", dump.name, flush=True)
    else:
        remote = Target("vultr")
        found = set(remote.sql(INVENTORY_SQL).splitlines())
        summary = db_digest(remote.sql, found)
        report = run(["infra/vultr/backup-dev.sh"]).decode().strip()
        dump, digest = verified_dump(report.split("/")[-1])
        print("Private backup sealed", round(monotonic() - start), "s", flush=True)
    restore_start = monotonic()
    with empty_database() as env:

        def sql(s):
            return run(["site/ops/psql.sh", "-qAt"], env, s.encode()).decode().strip()

        restore_database(env, dump, sql)
        restored = set(sql(INVENTORY_SQL).splitlines())
        tables = scope(restored)
        validate_exclusions(sql, restored)
        require(
            summary == db_digest(sql, restored),
            "An edit occurred during the dump or the restored rows differ. Repeat the check.",
        )
        print(
            "Compared all data tables and confirmed",
            len(EMPTY & restored),
            "empty credential tables in",
            round(monotonic() - restore_start),
            "s",
            flush=True,
        )
        snapshot = boundaries(sql)
        print(
            "Snapshot held offline. Schedules / pending notices / active staff",
            snapshot["scheduled"],
            snapshot["pending"],
            snapshot["accounts"],
            flush=True,
        )
        inventory = (
            EDITOR
            + (
                " OR object_key IN (SELECT object_key FROM video_files)"
                if "video_files" in restored
                else ""
            )
            + " ORDER BY object_key;"
        )
        require(
            sql("""SELECT last_value+is_called::integer>coalesce((SELECT max(id) FROM
            (SELECT id FROM media UNION ALL SELECT id FROM articles) t),0) AND last_value>=200000000 FROM content_id""")
            == "t",
            "ID sequence collision",
        )
        if "automation_terms" in tables:
            require(
                sql(
                    "SELECT last_value+is_called::integer>coalesce((SELECT max(id) FROM automation_terms),0) FROM content_id"
                )
                == "t",
                "Term ID sequence collision",
            )
        if "reader_comments" in tables:
            require(
                sql(
                    "SELECT last_value+is_called::int>coalesce((SELECT max(id) FROM reader_comments),0) AND last_value>=200000000 FROM comment_id"
                )
                == "t",
                "Comment sequence collision",
            )
        require(
            sql("SELECT count(*) FROM pg_constraint WHERE NOT convalidated") == "0",
            "Unvalidated constraint",
        )
        counts = sql("""SELECT (SELECT count(*) FROM articles),(SELECT count(*) FROM versions),
            (SELECT count(*) FROM media),(SELECT count(*) FROM wp_image_routes)""")
        print(
            "Restored articles / revisions / media / image routes",
            counts,
            "matched",
            len(tables),
            "tables",
            flush=True,
        )
        rows = list(read_rows(sql(inventory)))
        require(rows, "Expected editor assets")
        if offline:
            verify_registered(sql, saved, rows)
            rows = saved
        elif args.include_candidates:
            from storage_audit import candidate_files

            receipts = candidate_files(sql, capture=args.increment)
            files = list(
                read_rows("\n".join(f"{key}|{digest}|{n}" for key, (digest, n) in receipts.items()))
            )
            known = {row[0]: row for row in rows}
            for row in files:
                require(known.setdefault(row[0], row) == row, "Conflicting fingerprints in backup")
            rows = list(known.values())
            require(
                shutil.disk_usage(DIR).free > 4 * sum(row[3] for row in rows),
                "Insufficient private restore space",
            )
        if offline:
            require(
                shutil.disk_usage(DIR).free > 3 * sum(row[3] for row in rows),
                "Insufficient private restore space",
            )
            verify_files(rows)
        else:
            archive_files(remote, rows)
        print("Verified private media copies at", round(monotonic() - start), "s", flush=True)
        restore_files(env, rows)
        print(
            "Private media files restored and verified",
            len(rows),
            sum(r[3] for r in rows),
            "bytes",
            flush=True,
        )
        require_isolation(sql)
        require(boundaries(sql) == snapshot, "Recovery state changed while inspecting files")
    if not offline:
        changes = drift(snapshot, boundaries(remote.sql))
        if changes:
            print("Snapshot is historical. Reconcile before any restart", ", ".join(changes), flush=True)
        seal(dump, digest, summary, rows)
        print("Verified for offline recovery", dump.name, flush=True)
    print(
        "Restore drill OK",
        round(monotonic() - start),
        "s. Use library_recovery.py separately to prove full photo coverage.",
    )


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit("Recovery interrupted: " + type(exc).__name__)
