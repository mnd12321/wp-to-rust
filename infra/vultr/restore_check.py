"""Back up the pinned private destination, then restore in a new offline disposable project.

Editor media and registered video are mirrored. --include-candidates adds a restore
of the archive review subset. A full independent image backup is still required.
"""

import argparse
import hashlib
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
# The destination may still be receiving immutable WP image batches. Compare the
# stable editorial tables separately, without locking out the copy or the editor.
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
    for key, _, digest, n in rows:
        path = OBJECTS / key
        require(sha(path) == digest and path.stat().st_size == n, "Backup content changed")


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
                "--entrypoint",
                "tar",
                "site",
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
        "--entrypoint",
        "bash",
        "site",
        "-ec",
        "set -o pipefail;cd /media;sha256sum --check --strict --status -",
    ]
    run(command, env, "".join(f"{digest}  {name}\n" for _, name, digest, _ in rows).encode())


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--include-candidates", action="store_true")
    args = cli.parse_args()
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
    remote = Target("vultr")
    found = set(remote.sql("SELECT tablename FROM pg_tables WHERE schemaname='public'").splitlines())
    tables = TABLES + tuple(name for name in OPTIONAL if name in found)
    has_video = "video_files" in tables
    compare = fingerprints(tables)
    inventory = (
        EDITOR
        + (" OR object_key IN (SELECT object_key FROM video_files)" if has_video else "")
        + " ORDER BY object_key;"
    )
    summary = remote.sql(compare)
    report = run(["infra/vultr/backup-dev.sh"]).decode().strip()
    label = report.split("/")[-1]
    require(re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{12}\.dump", label), "Unexpected archive name")
    dump = DIR / label
    require(sha(dump).startswith(dump.stem.split("-")[-1]), "Invalid archive")
    print("Private backup sealed", round(monotonic() - start), "s", flush=True)
    with empty_database() as env:

        def sql(s):
            return run(["site/ops/psql.sh", "-qAt"], env, s.encode()).decode().strip()

        require(
            sql("SELECT current_database(),current_setting('listen_addresses')=''") == "econdev|t",
            "Not an isolated database",
        )
        sql("CREATE ROLE newsroom LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;")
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
        require(
            summary == sql(compare),
            "An edit occurred during the dump or the restored rows differ. Repeat the check.",
        )
        require(
            sql("""SELECT last_value+is_called::integer>coalesce((SELECT max(id) FROM
            (SELECT id FROM media UNION ALL SELECT id FROM articles) t),0) AND last_value>=200000000 FROM content_id""")
            == "t",
            "ID sequence collision",
        )
        if "ability_keys" in tables:
            require(sql("SELECT count(*) FROM ability_keys") == "0", "Do not restore tool credentials")
        if "automation_sources" in tables:
            require(
                sql("SELECT count(*) FROM automation_keys") == "0", "Do not restore machine credentials"
            )
            require(
                sql(
                    "SELECT last_value+is_called::integer>coalesce((SELECT max(id) FROM automation_terms),0) FROM content_id"
                )
                == "t",
                "Term ID sequence collision",
            )
        if "staff_control" in tables:
            require(
                sql("SELECT count(*) FROM staff_invites") == "0",
                "Outstanding invites must not be restored",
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
        if args.include_candidates:
            from storage_audit import candidate_files

            receipts = candidate_files(sql)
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
        archive_files(remote, rows)
        restore_files(env, rows)
        print(
            "Private media files restored and verified",
            len(rows),
            sum(r[3] for r in rows),
            "bytes",
            flush=True,
        )
    print(
        "Restore drill OK",
        round(monotonic() - start),
        "s. A full independent WordPress image backup is still required.",
    )


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit("Recovery interrupted: " + type(exc).__name__)
