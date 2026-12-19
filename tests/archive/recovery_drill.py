"""Two isolated PostgreSQL projects. No site process, ports or external calls."""

import hashlib
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/vultr"))
import restore_check as recovery

# Only generated data and non-authenticating placeholders in the source.
SEED = """
BEGIN;
UPDATE staff_control SET origin='http://localhost:4281';
INSERT INTO staff_accounts(login,byline,role) VALUES('recovery.test','연습','editor');
INSERT INTO staff_invites SELECT repeat('1',64),id,epoch,now()+interval '1 hour' FROM staff_accounts;
INSERT INTO ability_keys(digest,account,epoch,expires)
    SELECT repeat('2',64),id,epoch,now()+interval '1 hour' FROM staff_accounts;
INSERT INTO automation_sources VALUES(gen_random_uuid(),'연습','http://127.0.0.1:4281',false);
INSERT INTO automation_keys SELECT repeat('3',64),id,'draft',now()+interval '1 hour',false FROM automation_sources;
INSERT INTO articles DEFAULT VALUES;
INSERT INTO versions(article_id,rev,doc,action) SELECT id,1,'{"title":"예약","slug":"scheduled","category":"car","blocks":[]}','schedule' FROM articles;
UPDATE articles SET head=1,planned=1,due=now()-interval '1 minute';
INSERT INTO reader_comments(article_id,content,receipt) SELECT id,'예시',gen_random_uuid() FROM articles;
INSERT INTO delivery_changes(cause,subject,revision) SELECT 'comment',id,1 FROM reader_comments;
INSERT INTO delivery_jobs(endpoint,path,change_id,state,due) SELECT 'purge','/',id,'queued',now() FROM delivery_changes;
INSERT INTO delivery_intents SELECT change_id,id,generation FROM delivery_jobs;
COMMIT;
"""

LATER = """
BEGIN;
UPDATE articles SET planned=NULL,due=NULL;
UPDATE staff_accounts SET role='contributor',active=false;
INSERT INTO articles DEFAULT VALUES;
INSERT INTO versions(article_id,rev,doc,action)
  SELECT id,1,'{"title":"백업 이후","slug":"after","category":"news","blocks":[]}','publish' FROM articles WHERE head IS NULL;
UPDATE articles SET head=1,live=1,published_at=now(),live_path='/news/after/' WHERE head IS NULL;
INSERT INTO reader_comments(article_id,content,receipt) SELECT id,'이후',gen_random_uuid() FROM articles WHERE live=1;
INSERT INTO delivery_attempts(job_id,generation,attempt,result) SELECT id,generation,1,'captured' FROM delivery_jobs;
UPDATE delivery_jobs SET state='captured',attempts=1,due=NULL;
COMMIT;
"""


def query(env):
    def sql(statement):
        return recovery.run(["site/ops/psql.sh", "-qAt"], env, statement.encode()).decode().strip()

    return sql


def main():
    if not __debug__ or os.environ.get("ECON_TEST_RUN"):
        raise SystemExit(2)
    os.umask(0o077)
    with TemporaryDirectory() as directory:
        private = Path(directory).resolve()
        artifact = b"deterministic test object"
        sha = hashlib.sha256(artifact).hexdigest()
        with recovery.empty_database() as original:
            source = query(original)
            recovery.run(["site/ops/migrate.sh"], original)
            source(SEED)
            source(
                f"INSERT INTO media_objects(object_key,sha256,byte_count) VALUES('{sha}-full','{sha}',{len(artifact)})"
            )
            names = set(source(recovery.INVENTORY_SQL).splitlines())
            before = recovery.db_digest(source, names)
            assert all(source(f"SELECT count(*) FROM {key}") == "1" for key in recovery.EMPTY)
            data = recovery.run(
                [
                    *recovery.COMPOSE,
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
                    *("--exclude-table-data=public." + key for key in sorted(recovery.EMPTY)),
                ],
                original,
            )
            digest = hashlib.sha256(data).hexdigest()
            dump = private / ("20261219T000000Z-" + digest[:12] + ".dump")
            dump.write_bytes(data)
            # Even a rolled back ID may have left this process. No row changed.
            source("BEGIN; DO $$BEGIN PERFORM nextval('content_id'); END$$; ROLLBACK;")
            assert recovery.db_digest(source, names) != before, "Sequence-only drift must be detected"
            source(LATER)
            current = recovery.boundaries(source)
            assert current["scheduled"] == 0 and current["pending"] == 0
            assert current["accounts"] == 0 and current["published"] == 1
            print("Created stale backup followed by cancellation, revocation, new IDs and notification")
        with recovery.empty_database() as test:
            restored = query(test)
            recovery.restore_database(test, dump, restored)
            found = set(restored(recovery.INVENTORY_SQL).splitlines())
            recovery.validate_exclusions(restored, found)
            assert found == names and before == recovery.db_digest(restored, found)
            stale = recovery.boundaries(restored)
            assert stale["scheduled"] == 1 and stale["pending"] == 1 and stale["accounts"] == 1
            assert stale["published"] == 0
            differences = recovery.drift(stale, current)
            assert set(differences) == {
                "scheduled",
                "pending",
                "accounts",
                "published",
                "permissions",
                "routes",
                "content",
                "comments",
                "plans",
                "dispatch",
            }, differences
            assert stale["comments"] < current["comments"] and stale["content"] < current["content"]
            assert restored("SELECT count(*) FROM delivery_attempts") == "0"
            assert restored("SELECT count(*) FROM published") == "0"
            recovery.require_isolation(restored)
            # Exercise high water marks only inside this disposable database.
            for name, key in [("content_id", "content"), ("comment_id", "comments")]:
                next_id = int(current[key])
                assert int(restored(f"SELECT setval('{name}',{next_id},false);")) == next_id
                assert int(restored(f"SELECT nextval('{name}')")) == next_id
            print("Detected stale rights, schedule, path, delivery and sequence state. Workers blocked")
            rows = list(recovery.read_rows(restored(recovery.EDITOR)))
            assert len(rows) == 1
            objects = private / "objects"
            objects.mkdir()
            (objects / rows[0][0]).write_bytes(artifact)
            with patch.object(recovery, "DIR", private), patch.object(recovery, "OBJECTS", objects):
                recovery.verify_files(rows)
                recovery.verify_registered(restored, rows, rows)
                recovery.restore_files(test, rows)
            recovery.require_isolation(restored)
            assert restored("SELECT count(*) FROM delivery_attempts") == "0"
            assert restored("SELECT count(*) FROM published") == "0"
            print(
                "Non-network restore, excluded credentials and IDs beyond the recorded high-water marks OK"
            )

        # A standalone repeat must have no way to obtain data from the source.
        with (
            patch.object(recovery, "DIR", private),
            patch.object(recovery, "OBJECTS", objects),
            patch.object(recovery, "Target", side_effect=AssertionError("No remote during replay")),
            patch.object(sys, "argv", ["restore_check.py", "--offline", dump.name]),
        ):
            recovery.seal(dump, digest, before, rows)
            recovery.main()


if __name__ == "__main__":
    main()
