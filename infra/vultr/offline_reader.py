"""Offline GET/HEAD-only proof of imported articles. No listeners or user roles from a recovery copy."""

import json
import re
import sys
from contextlib import contextmanager

import restore_check as db

sys.path.insert(0, str(db.BASE / "tests/archive"))
from restore_check import require

# Explicit list of permitted reader inputs. Everything else contributes its schema only.
READER = set(
    """articles versions paths media media_variants wp_imports wp_blocks wp_sitemap_images
reader_authors reader_tags info_pages info_location channel_config reader_index wp_reconciliation
wp_search_reference wp_videos video_files reader_comments attachment_discussions discussion_settings
live_assets wp_static_responses wp_review_issues wp_figure_blocks wp_recovered publisher_identity reader_freshness
reader_redirects media_objects wp_image_routes wp_image_owners wp_offloaded picture_sources
stock_names stock_versions""".split()
)
POSTGRES = [*db.COMPOSE, "exec", "-T", "--user", "postgres", "db"]


def scrubbed(env, sql):
    db.require_isolation(sql)
    tables = set(sql(db.INVENTORY_SQL).splitlines())
    db.scope(tables)
    require(READER <= tables, "Missing isolated reader inputs")
    included = ",".join("'" + table + "'" for table in sorted(READER))
    require(
        not sql(f"""SELECT DISTINCT conrelid::regclass,confrelid::regclass FROM pg_constraint
        WHERE contype='f' AND conrelid::regclass::text IN ({included})
        AND confrelid::regclass::text NOT IN ({included})"""),
        "Missing parent table in anonymous reader proof",
    )
    require(
        sql("SELECT count(*) FROM distribution_changes") == "0",
        "Reconcile distribution settings before proof",
    )
    skip = ["--exclude-table-data=public." + t for t in sorted(tables - READER)]
    return db.run(
        [
            *POSTGRES,
            "pg_dump",
            "--no-owner",
            "--no-privileges",
            "--no-blobs",
            "-Fc",
            "-Z1",
            *skip,
            "-U",
            "postgres",
            "-d",
            "econdev",
        ],
        env,
    )


def read_only(env, backup):
    # A physically separate scratch instance with just the projections and
    # no media mount. Never enable login on the restored role.
    def sql(statement):
        return db.run(["site/ops/psql.sh", "-qAt"], env, statement.encode()).decode().strip()

    require(
        sql(
            "SELECT current_database(),current_setting('listen_addresses')='',count(*) FROM pg_roles WHERE rolname='newsroom'"
        )
        == "econdev|t|0",
        "Expected empty reader DB",
    )
    sql("""CREATE ROLE newsroom LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOINHERIT NOREPLICATION;
        ALTER ROLE newsroom SET default_transaction_read_only=on;
        ALTER ROLE newsroom SET statement_timeout='60s';""")
    db.run(
        [
            *POSTGRES,
            "pg_restore",
            "--no-owner",
            "--no-privileges",
            "--exit-on-error",
            "--single-transaction",
            "-U",
            "postgres",
            "-d",
            "econdev",
        ],
        env,
        backup,
    )
    tables = set(sql(db.INVENTORY_SQL).splitlines())
    db.scope(tables)
    require(
        sql("SELECT " + "+".join(f"(SELECT count(*) FROM {t})" for t in sorted(tables - READER))) == "0",
        "Unexpected extra copied data",
    )
    sql("""REVOKE CREATE ON SCHEMA public FROM PUBLIC;
         REVOKE TEMPORARY ON DATABASE econdev FROM PUBLIC;
         GRANT SELECT ON ALL TABLES IN SCHEMA public TO newsroom;""")
    require(
        sql("""SELECT count(*) FROM pg_class c JOIN pg_namespace ns ON c.relnamespace=ns.oid
        WHERE ns.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND
        has_table_privilege('newsroom',c.oid,'INSERT,UPDATE,DELETE,TRUNCATE')""")
        == "0",
        "Unexpected writes allowed in proof DB",
    )
    return sql


def requests(env, inputs):
    ident = env["ECON_TEST_RUN"]
    require(
        re.fullmatch(r"[0-9]{11}", ident) and env["ECON_INTEGRATION_TEST"] == "disposable",
        "Unexpected rehearsal project",
    )
    volume = f"econmingle-check-{ident}_db_sock"
    require(
        db.run(["docker", "volume", "inspect", "--format", "{{.Name}}", volume]).decode().strip()
        == volume,
        "Missing rehearsal socket",
    )
    server = db.BASE / "site/dist/bin/server"
    require(server.is_file() and server.resolve() == server, "Build the local isolated reader first")
    data = b"".join(json.dumps(r).encode() + b"\n" for r in inputs)
    out = db.run(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network",
            "none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user",
            "65534:65534",
            "--pids-limit=90",
            "--memory=820m",
            "-i",
            "--mount",
            f"type=volume,src={volume},dst=/var/run/postgresql,readonly",
            "--mount",
            f"type=bind,src={server},dst=/app/server,readonly",
            "--entrypoint",
            "/app/server",
            "postgres:17-bookworm",
            "--reader-proof",
        ],
        env,
        data,
    )
    result = list(map(json.loads, out.splitlines()))
    require(len(result) == len(inputs), "Missing anonymous proof")
    return result


def increment_captions(env, sql):
    """Historical increment backups can predate the reader's caption view."""
    require(
        env.get("ECON_INTEGRATION_TEST") == "disposable"
        and env.get("ECON_LOOP_PORT") == "4281"
        and re.fullmatch(r"[0-9]{11}", env.get("ECON_TEST_RUN", "")),
        "Expected isolated increment reader",
    )
    if sql("SELECT to_regclass('public.wp_caption_marks') IS NULL") == "t":
        sql((db.BASE / "site/migrations/039_captions.sql").read_text())
    require(
        sql("""SELECT relkind='v' AND 'security_barrier=true'=ANY(reloptions)
                AND has_table_privilege('newsroom',oid,'SELECT')
                AND NOT has_table_privilege('newsroom',oid,'INSERT,UPDATE,DELETE,TRUNCATE')
                FROM pg_class WHERE oid=to_regclass('public.wp_caption_marks')""")
        == "t",
        "Expected read-only caption view",
    )


@contextmanager
def anonymous(source):
    compressed = scrubbed(source.env, source.sql)
    with db.empty_database() as env:
        sql = read_only(env, compressed)
        del compressed
        # Only this fresh second database is adapted. Keep the verified restore untouched.
        increment_captions(env, sql)
        require(
            sql("SELECT count(*) FROM published") == source.sql("SELECT count(*) FROM published"),
            "Reader copy count mismatch",
        )
        db.require_isolation(source.sql)
        yield sql, lambda rows: requests(env, rows)
    db.require_isolation(source.sql)
