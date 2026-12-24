"""Check supplemental public replies only on a fresh, disposable PostgreSQL project."""

import select
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tests/archive"), str(BASE / "infra/vultr")]
from append_set import Batch
from reader_scope import SEED, db
from supplement import APPEND_LOCKS, first_stage

# Article 1 has a visible root, a pending parent and its approved but hidden child.
# A fourth comment belongs to a different article.
PREPARE = """
UPDATE articles SET published_at=now()-interval '2 hours' WHERE id=3;
INSERT INTO wp_imports(article_id,guid,source_digest)
 VALUES(1,'test-a',repeat('1',64)),(3,'test-b',repeat('2',64));
UPDATE reader_comments SET posted=now()-interval '30 minutes';
INSERT INTO reader_comments(id,article_id,parent,source_parent,content,status,attachment)
 VALUES(5,1,NULL,0,'attached','approved',11),
       (6,1,NULL,20,'previously detached','approved',NULL);
INSERT INTO discussion_settings(article_id,accepting,original_count) VALUES(1,true,3),(3,true,1);
"""
STATE = """SELECT id,article_id,parent,source_parent,posted,status FROM reader_comments ORDER BY id;
SELECT * FROM discussion_settings ORDER BY article_id;
SELECT count(*) FROM events;
SELECT count(*) FROM delivery_jobs;
SELECT last_value,is_called FROM comment_id;"""


def overlapping_moderation(env, stage, notes, sql):
    """The real append table lock must reject a concurrent moderation write."""
    before = sql(STATE)
    with subprocess.Popen(
        ["site/ops/psql.sh", "-qAt"],
        cwd=BASE,
        env=env,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as editor:

        def held(statement):
            editor.stdin.write(statement + ";\n")
            editor.stdin.flush()
            if not select.select([editor.stdout], [], [], 10)[0]:
                raise AssertionError("Missing private moderation acknowledgement")
            assert editor.stdout.readline().strip() == "ready"

        held("""BEGIN; SET LOCAL idle_in_transaction_session_timeout='20s';
               UPDATE reader_comments SET status='pending',version=version+1 WHERE id=1;
               SELECT 'ready'""")
        try:
            stage(notes, reject="lock")
            assert sql(STATE) == before
        finally:
            held("ROLLBACK; SELECT 'ready'")
            editor.stdin.close()
            assert editor.wait(timeout=10) == 0
    assert sql(STATE) == before
    print("Concurrent ancestor moderation blocks the complete batch without changing totals", flush=True)


def trial(env):
    def sql(program, reject=False):
        result = subprocess.run(
            ["site/ops/psql.sh", "-qAt"],
            cwd=BASE,
            env=env,
            capture_output=True,
            input=program.encode(),
            timeout=30,
        )
        if reject == "lock":
            assert result.returncode and b"could not obtain lock on relation" in result.stderr, (
                result.stderr[-320:]
            )
        elif reject:
            assert result.returncode and any(
                failure in result.stderr
                for failure in (
                    b"public discussion evidence",
                    b"Inserted discussion differs",
                    b"foreign key constraint",
                    b"duplicate key value",
                )
            ), result.stderr[-320:]
        elif result.returncode:
            raise AssertionError(result.stderr[-320:])
        return result.stdout.decode().strip()

    migrations = sorted((BASE / "site/migrations").glob("[0-9]*.sql"))
    sql("\n".join(p.read_text() for p in migrations))
    sql(SEED + PREPARE)
    before = sql(STATE)
    stamp = sql(
        "SELECT to_char(now() AT TIME ZONE 'UTC'-interval '1 minute','YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')"
    )
    earlier = sql(
        "SELECT to_char(now() AT TIME ZONE 'UTC'-interval '45 minutes','YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')"
    )
    reply = dict(
        id=7,
        article=1,
        parent=1,
        author="독자",
        content="답글",
        expected=3,
        accepting=True,
        published=stamp,
    )
    child = dict(reply, id=8, parent=7)
    notes = [child, reply]

    def stage(rows, skip=False, rollback=False, reject=False):
        prefix = "\\set first_append " + ("false" if skip else "true") + "\nBEGIN;\n"
        tail = "ROLLBACK;\n" if rollback else "COMMIT;\n"
        return sql(
            prefix
            + APPEND_LOCKS
            + "\n"
            + first_stage("supplement.sql", [{"tags": [], "approved": rows}])
            + tail,
            reject,
        )

    stage(notes, rollback=True)
    assert sql(STATE) == before
    bad = [
        [dict(reply, parent=2)],
        [dict(reply, parent=3)],
        [dict(reply, parent=4)],
        [dict(reply, parent=5)],
        [dict(reply, parent=7)],
        [dict(reply, parent=13)],
        [dict(reply, id=20, parent=0)],
        [dict(reply, expected=2)],
        [dict(reply, accepting=False)],
        [dict(reply, published=earlier)],
        [dict(reply, id=16, parent=12)],
        [child],
        [*notes, dict(reply, id=9, parent=8)],
    ]
    for rows in bad:
        stage(rows, reject=True)
        assert sql(STATE) == before
    stage(notes)
    Batch.verify_approvals(SimpleNamespace(step=SimpleNamespace(comments=notes)), sql)
    assert (
        sql("SELECT id,parent,depth,root_id FROM visible_comments WHERE id IN (7,8) ORDER BY id")
        == "7|1|2|1\n8|7|3|1"
    )
    after = sql(STATE)
    stage(notes, skip=True)
    assert sql(STATE) == after
    # A subsequent capture can also reference an already imported response.
    late = [dict(reply, id=10, parent=7, expected=5)]
    overlapping_moderation(env, stage, late, sql)
    stage(late)
    Batch.verify_approvals(SimpleNamespace(step=SimpleNamespace(comments=late)), sql)
    assert sql("SELECT id,parent,depth,root_id FROM visible_comments WHERE id=10") == "10|7|3|1"
    saved = sql(STATE)
    assert (
        sql("""BEGIN; UPDATE reader_comments SET status='pending',version=version+1 WHERE id=1;
    SELECT count(*) FROM visible_comments WHERE id IN (1,7,8,10);ROLLBACK;""")
        == "0"
    )
    assert sql(STATE) == saved
    assert sql(STATE).splitlines()[-3:] == before.splitlines()[-3:]
    print(
        "Private reply fixture OK, reversed input, prior batch, three levels, rollback, replay and",
        len(bad),
        "rejected groups",
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required")
    with db.empty_database() as env:
        trial(env)
