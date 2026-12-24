"""Anonymous submissions on an empty test database only. No real contact data or mail."""

import json
import os
import re
import select
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tests/archive"))
from https_trial import container, mount, volume
from reader_scope import ROOT, SEED, db

EXTRA = """
INSERT INTO info_pages(id,path,published,modified,contents) VALUES
(1,'/contact/',now(),now(),'{"title":"Sample","events":[{}],"meta":{},"consent":"Synthetic","image":null}');
"""
EXAMPLE = "@".join(("form", "example.test"))
CONTACT = f"intake.contact('00000000-0000-4000-8000-000000000101'::uuid,3,'User','{EXAMPLE}','Question',true,encode(sha256(convert_to('Synthetic','UTF8')),'hex'),'')"
COMMENT = "intake.respond('00000000-0000-4000-8000-000000000102'::uuid,1,0,'Hello','')"


@contextmanager
def fixture():
    # A third peer mapping is needed only for the disposable synthetic writer.
    with TemporaryDirectory(dir=BASE / ".local/dev") as config, db.empty_database() as env:
        key = env["ECON_TEST_RUN"]
        assert re.fullmatch("[0-9]{11}", key) and env["ECON_INTEGRATION_TEST"] == "disposable"
        project = "econmingle-check-" + key
        stage = Path(config)
        hba = (ROOT / "pg_hba.conf").read_text()
        assert hba.endswith("local all all reject\n")
        (stage / "pg_hba.conf").write_text(
            hba.replace(
                "local all all reject",
                "local econdev econ_intake peer map=econ_forms\nlocal all all reject",
            )
        )
        (stage / "pg_ident.conf").write_text(
            (ROOT / "pg_ident.conf").read_text() + "econ_forms proxy econ_intake\n"
        )
        for file in stage.glob("*.conf"):
            file.chmod(0o644)
        scoped = dict(
            env,
            ECON_CONFIG_DIR=str(stage),
            ECON_VAULT_DIR=str(BASE / ".local/dev/test-vault" / key),
            COMPOSE_DISABLE_ENV_FILE="1",
        )
        db.run(
            [
                "docker",
                "compose",
                "--env-file",
                "/dev/null",
                "--project-name",
                project,
                "-f",
                str(BASE / "site/ops/compose.yaml"),
                "up",
                "-d",
                "--no-deps",
                "--force-recreate",
                "--wait",
                "db",
            ],
            scoped,
        )

        def sql(statement):
            p = subprocess.run(
                ["site/ops/psql.sh", "-qAt"],
                input=statement.encode(),
                cwd=BASE,
                env=env,
                capture_output=True,
                timeout=65,
            )
            if p.returncode:
                # The fixture is synthetic, but never return inputs or database details to clients.
                raise RuntimeError(p.stderr.decode(errors="replace").splitlines()[:2])
            return p.stdout.decode().strip()

        assert sql("SELECT current_database(),current_setting('listen_addresses')=''") == "econdev|t"
        sql("\n".join(p.read_text() for p in sorted((BASE / "site/migrations").glob("[0-9]*.sql"))))
        sql(SEED + EXTRA)
        sql((ROOT / "schema.sql").read_text())
        sql((ROOT / "intake.sql").read_text())

        def peer(statement, uid=13, user="econ_intake", expect="ok"):
            p = subprocess.run(
                [
                    *db.COMPOSE,
                    "exec",
                    "-T",
                    "--user",
                    str(uid),
                    "db",
                    "psql",
                    "-X",
                    "-qAt",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-v",
                    "VERBOSITY=verbose",
                    "-U",
                    user,
                    "-d",
                    "econdev",
                ],
                input=statement.encode(),
                cwd=BASE,
                env=env,
                capture_output=True,
                timeout=25,
            )
            if expect == "ok":
                if p.returncode:
                    raise RuntimeError(p.stderr.decode(errors="replace").splitlines()[:2])
            elif expect == "busy":
                assert p.returncode and b"too many connections for role" in p.stderr
            elif expect == "peer":
                assert p.returncode and b"Peer authentication failed" in p.stderr
            else:
                assert p.returncode and b"42501:" in p.stderr, (p.returncode, p.stderr[:90])
            return p.stdout.decode().strip()

        yield env, sql, peer


def permissions(sql, peer):
    policy = (BASE / "site/src/intake_access.sql").read_text()
    assert peer(policy) == "t"
    assert peer("SET search_path=pg_catalog,public;" + policy) == "f"
    # One change at a time, always back out even if an assertion fails.
    for drift, undo in [
        (
            "GRANT SELECT ON public.versions TO econ_intake",
            "REVOKE SELECT ON public.versions FROM econ_intake",
        ),
        (
            "GRANT SELECT(content) ON public.reader_comments TO econ_intake",
            "REVOKE SELECT(content) ON public.reader_comments FROM econ_intake",
        ),
        (
            "GRANT TEMP ON DATABASE econdev TO econ_intake",
            "REVOKE TEMP ON DATABASE econdev FROM econ_intake",
        ),
        (
            "GRANT USAGE ON SEQUENCE public.comment_id TO econ_intake",
            "REVOKE USAGE ON SEQUENCE public.comment_id FROM econ_intake",
        ),
        (
            "GRANT EXECUTE ON FUNCTION public.sitemap_assets(jsonb) TO econ_intake",
            "REVOKE EXECUTE ON FUNCTION public.sitemap_assets(jsonb) FROM econ_intake",
        ),
        (
            "GRANT SELECT ON public.inquiries TO econ_post_gate",
            "REVOKE SELECT ON public.inquiries FROM econ_post_gate",
        ),
        (
            "GRANT UPDATE(message) ON public.inquiries TO econ_contact_gate",
            "REVOKE UPDATE(message) ON public.inquiries FROM econ_contact_gate",
        ),
        (
            "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA intake TO PUBLIC",
            "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA intake FROM PUBLIC",
        ),
        (
            "REVOKE USAGE ON SCHEMA intake FROM econ_intake",
            "GRANT USAGE ON SCHEMA intake TO econ_intake",
        ),
        (
            "REVOKE USAGE ON SCHEMA public FROM econ_post_gate",
            "GRANT USAGE ON SCHEMA public TO econ_post_gate",
        ),
        (
            "GRANT EXECUTE ON FUNCTION public.sitemap_assets(jsonb) TO econ_post_gate",
            "REVOKE EXECUTE ON FUNCTION public.sitemap_assets(jsonb) FROM econ_post_gate",
        ),
        (
            "GRANT CONNECT ON DATABASE econdev TO econ_contact_gate",
            "REVOKE CONNECT ON DATABASE econdev FROM econ_contact_gate",
        ),
        ("GRANT USAGE ON SCHEMA intake TO newsroom", "REVOKE USAGE ON SCHEMA intake FROM newsroom"),
        ("ALTER ROLE econ_post_gate LOGIN", "ALTER ROLE econ_post_gate NOLOGIN"),
        ("GRANT econ_contact_gate TO econ_intake", "REVOKE econ_contact_gate FROM econ_intake"),
        (
            "ALTER FUNCTION intake.respond(uuid,bigint,bigint,text,text) SET search_path=pg_catalog,public",
            "ALTER FUNCTION intake.respond(uuid,bigint,bigint,text,text) SET search_path=pg_catalog,pg_temp",
        ),
    ]:
        sql(drift)
        try:
            assert peer(policy) == "f", drift
        finally:
            sql(undo)
    assert peer(policy) == "t"
    print(
        "Only two execution grants, exact owner columns, search paths and 16 changes rejected",
        flush=True,
    )


def check(sql, peer):
    assert peer("SELECT session_user,current_user") == "econ_intake|econ_intake"
    for uid, other in [
        (13, "newsroom"),
        (13, "econ_reader"),
        (13, "postgres"),
        (33, "econ_intake"),
        (65534, "econ_intake"),
    ]:
        peer("SELECT 1", uid, other, "peer")
    for q in (
        "CREATE TEMP TABLE test_private(id integer)",
        "CREATE TABLE intake.bad(id integer)",
        "SELECT * FROM public.versions",
        "SELECT * FROM public.inquiries",
        "SELECT * FROM public.staff_keys",
        "SELECT * FROM reader.published",
        "SELECT * FROM public.reader_comments",
        "SET ROLE newsroom",
        "SET ROLE econ_contact_gate",
        "SET ROLE econ_post_gate",
        "SET ROLE econ_reader",
    ):
        peer(q, expect="denied")
    for who, n in [("econ_reader", 33), ("newsroom", 65534)]:
        peer("SELECT " + CONTACT, n, who, "denied")
        peer("SELECT " + COMMENT, n, who, "denied")
    assert peer("SELECT " + COMMENT) == "202"
    assert peer("SELECT " + COMMENT) == "202"
    assert peer("SELECT " + COMMENT.replace("Hello", "Changed")) == "409"
    assert peer("SELECT " + CONTACT) == "202"
    assert peer("SELECT " + CONTACT) == "202"
    assert peer("SELECT " + CONTACT.replace("Question", "Changed")) == "409"
    assert (
        sql("SELECT count(*) FROM reader_comments WHERE receipt IS NOT NULL AND status='pending'") == "1"
    )
    assert (
        sql("SELECT count(*) FROM inquiries WHERE delivery='queued' AND state='pending' AND rehearsal")
        == "1"
    )
    assert sql("SELECT count(*) FROM inquiry_events WHERE action='receive' AND actor IS NULL") == "1"
    assert sql("SELECT count(*) FROM inquiry_mailbox") == "0"
    assert peer("SELECT count(*) FROM reader.visible_comments", 33, "econ_reader") == "1"
    print(
        "Separate peers, no table, staff, draft or inbox access. Pending and same-request replays OK",
        flush=True,
    )


def build():
    records = db.run(
        [
            "site/ops/cargo.sh",
            "test",
            "--locked",
            "--offline",
            "--no-run",
            "--test",
            "intake",
            "--message-format=json",
            "-j",
            "2",
        ]
    )
    found = [
        row["executable"]
        for row in map(json.loads, records.splitlines())
        if row["reason"] == "compiler-artifact"
        and row["target"]["name"] == "intake"
        and row["executable"]
    ]
    assert len(found) == 1 and re.fullmatch(
        "/build/debug/(?:deps|build/econmingle/[0-9a-f]{16}/out)/intake-[0-9a-f]{16}", found[0]
    )
    return BASE / ".local/dev" / found[0].lstrip("/")


def rust(binary, env, sql, peer):
    project = "econmingle-check-" + env["ECON_TEST_RUN"]
    output = db.run(
        [
            "docker",
            "run",
            "--rm",
            *container("none", "13:13"),
            "-e",
            "ECON_INTEGRATION_TEST=disposable",
            *mount(binary, "/test-intake"),
            *volume(project + "_db_sock", "/var/run/postgresql"),
            "--entrypoint",
            "/test-intake",
            "postgres:17-bookworm",
            "--ignored",
            "--exact",
            "isolated_submissions",
        ],
        env,
        timeout=110,
    )
    assert b"1 passed" in output and b"0 failed" in output
    assert (
        sql("SELECT count(*) FROM reader_comments WHERE receipt IS NOT NULL AND status='pending'") == "3"
    )
    assert (
        sql("SELECT count(*) FROM inquiries WHERE delivery='queued' AND state='pending' AND rehearsal")
        == "6"
    )
    assert sql("SELECT count(*) FROM inquiry_events WHERE action='receive' AND actor IS NULL") == "6"
    assert sql("SELECT count(*) FROM inquiry_mailbox") == "0"
    assert peer("SELECT count(*) FROM reader.visible_comments", 33, "econ_reader") == "1"
    print(
        "Isolated Rust routes, same-origin, validation, 50 simultaneous requests, 12 retries and no mail OK",
        flush=True,
    )


def moderation(sql, peer):
    # Check that closing an article does not affect an acknowledged receipt.
    sql("INSERT INTO discussion_settings(article_id,accepting,original_count) VALUES(1,false,1)")
    assert peer("SELECT " + COMMENT) == "202"
    assert peer("SELECT " + COMMENT.replace("0102'", "0103'")) == "403"
    sql("UPDATE discussion_settings SET accepting=true WHERE article_id=1")
    # Identity, validation and moderation also apply to clients calling SQL directly.
    assert (
        peer("SELECT " + COMMENT.replace("0102'", "0103'").replace("Hello", "www.example.test")) == "202"
    )
    assert peer("SELECT " + COMMENT.replace("0102'", "0104'").replace("Hello", EXAMPLE)) == "422"
    assert (
        peer("SELECT " + CONTACT.replace("0101'", "0105'").replace("@example.test", "@example.org"))
        == "422"
    )
    assert peer("SELECT " + CONTACT.replace("0101'", "0105'").replace(",'')", ",'example')")) == "202"
    assert (
        peer(
            "SELECT "
            + CONTACT.replace("0101'", "0106'").replace("Question", "https://a https://b https://c")
        )
        == "202"
    )
    assert sql("SELECT count(*) FROM reader_comments WHERE suspect AND status='pending'") == "1"
    assert (
        sql("SELECT count(DISTINCT risk) FROM inquiries WHERE state='spam' AND delivery='held'") == "2"
    )
    assert sql("SELECT count(*) FROM inquiry_events WHERE action='spam' AND actor IS NULL") == "2"
    assert sql("SELECT count(*) FROM inquiry_mailbox") == "0"
    assert peer("SELECT count(*) FROM reader.visible_comments", 33, "econ_reader") == "1"
    print("Closed comments, receipt replay, suspect URLs, contact trapping and privacy OK", flush=True)


def saturation(env, sql, peer):
    # Keep the maximum number of form connections idle, then query as a reader.
    # A client with no open transaction can be closed simply by ending its stdin.
    clients = []
    try:
        for _ in range(4):
            p = subprocess.Popen(
                [
                    *db.COMPOSE,
                    "exec",
                    "-T",
                    "--user",
                    "13",
                    "db",
                    "psql",
                    "-X",
                    "-qAt",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-U",
                    "econ_intake",
                    "-d",
                    "econdev",
                ],
                cwd=BASE,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            clients.append(p)
            p.stdin.write(b"SELECT 1;\n")
            p.stdin.flush()
            assert select.select([p.stdout], [], [], 12)[0] and p.stdout.readline() == b"1\n"
        assert sql("SELECT count(*) FROM pg_stat_activity WHERE usename='econ_intake'") == "4"
        peer("SELECT 1", expect="busy")
        assert peer("SELECT count(*) FROM reader.published", 33, "econ_reader") == "1"
    finally:
        for p in clients:
            try:
                p.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
    assert peer("SELECT 1") == "1"
    print(
        "Four intake clients, excess declined, reader unaffected and then intake recovered", flush=True
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required")
    os.umask(0o077)
    binary = build()
    with fixture() as (env, sql, peer):
        permissions(sql, peer)
        check(sql, peer)
        rust(binary, env, sql, peer)
        moderation(sql, peer)
        saturation(env, sql, peer)
