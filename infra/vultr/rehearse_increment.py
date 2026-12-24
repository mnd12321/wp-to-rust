"""Replay a verified publication increment twice on an isolated, restored database.

No network, application, staff roles, live origin or SSH. Missing XML/HTML proofs never
fall back to private paths. Byte-level verification is a separate private HTTP check.
"""

import argparse
import json
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import restore_check as db
from bundle import apply_bundle
from increment import inspect, load
from offline_reader import anonymous
from press import history, protected
from publication import ARCHIVE, require
from target import TransferError


class Rejected(TransferError):
    """Only the specific, expected guard can satisfy a negative drill."""


def diagnose(stderr):
    # Never echo COPY rows, SQL parameters, relation names or driver diagnostics.
    errors = re.findall(rb"(?m)^ERROR:[ \t]+([0-9A-Z]{5}):[ \t]+([^\r\n]*)", stderr)
    if len(errors) == 1:
        code, reason = errors[0]
        if code == b"55P03" and re.fullmatch(rb'could not obtain lock on relation "[a-z_]+"', reason):
            return "busy"
        if code == b"P0001":
            if reason == b"Missing imported article or invalid thread":
                return "thread"
            if reason == b"Append checkpoint changed":
                return "checkpoint"
    return "unrecognized"


@contextmanager
def expected_rejection(reason):
    try:
        yield
    except Rejected as exc:
        require(str(exc) == reason, "Unexpected cause of restored transaction failure")
    else:
        raise TransferError("Invalid restored transaction was accepted")


class Replica:
    def __init__(self, env):
        require(
            env.get("ECON_INTEGRATION_TEST") == "disposable"
            and re.fullmatch("[0-9]{11}", env.get("ECON_TEST_RUN", "")),
            "Exclusive validation belongs to the disposable restore only",
        )
        self.env = env.copy()

    def _plain(self, statement):
        return db.run(["site/ops/psql.sh", "-qAt"], self.env, statement.encode()).decode().strip()

    def sql(self, statement):
        if "NOWAIT;" not in statement:
            return self._plain(statement)
        require(
            statement.startswith("\\set ON_ERROR_STOP on\nBEGIN;\n")
            and statement.endswith(("\nCOMMIT;\n", "\nROLLBACK;\n")),
            "Expected a bounded restore transaction",
        )
        locks = re.findall(
            r"(?m)^LOCK TABLE ([a-z_,\n ]+) IN SHARE ROW EXCLUSIVE MODE NOWAIT;", statement
        )
        require(
            len(locks) == statement.count("NOWAIT;")
            and all(re.fullmatch("[a-z_]+", t.strip()) for group in locks for t in group.split(",")),
            "Unknown lock inventory",
        )
        for attempt in range(3):
            proc = subprocess.run(
                ["site/ops/psql.sh", "-qAt", "-v", "VERBOSITY=verbose"],
                cwd=db.BASE,
                env=self.env,
                input=statement.encode(),
                capture_output=True,
                timeout=500,
            )
            if not proc.returncode:
                return proc.stdout.decode().strip()
            kind = diagnose(proc.stderr) if proc.returncode == 3 else "unrecognized"
            if kind in ("thread", "checkpoint"):
                raise Rejected(kind)
            require(kind == "busy", "Unexpected restored transaction failure")
            if attempt == 2:
                break
            # All statements ran inside a transaction that failed to take a
            # NOWAIT lock. Let automatic maintenance on restored tables finish.
            # Never retry a network error, ambiguous commit, or the live target.
            self._plain(
                "BEGIN;SET LOCAL lock_timeout='90s';LOCK TABLE "
                + ",".join(locks)
                + " IN SHARE ROW EXCLUSIVE MODE;ROLLBACK;"
            )
        raise TransferError("Restore is busy")


def tags(capture):
    selected = {}
    for post in load(ARCHIVE / "increments" / capture / "published-delta.json"):
        for entry in post["terms"]:
            if entry["kind"] == "post_tag":
                name = unescape(entry["name"])
                slug = entry["slug"]
                require(selected.setdefault(name, slug) == slug, "Ambiguous tag")
    return selected


def verify_tags(sql, expected):
    actual = {
        name: slug
        for name, slug in map(
            json.loads, sql("SELECT json_build_array(name,slug) FROM reader_tags").splitlines()
        )
    }
    require(
        all(actual.get(name) == slug for name, slug in expected.items()),
        "Review new or changed tag addresses before rehearsal",
    )


def initial(sql, articles):
    ids = ",".join(str(p["id"]) for p in articles)
    require(sql(f"SELECT count(*) FROM articles WHERE id IN ({ids})") == "0", "Article already present")
    return ids


def state(sql):
    statement = """SELECT json_build_array(
     (SELECT count(*) FROM published),(SELECT count(*) FROM versions),(SELECT count(*) FROM media),
     (SELECT count(*) FROM discussion_settings),(SELECT count(*) FROM wp_sitemap_images),
     (SELECT count(*) FROM sitemap_entries),(SELECT count(*) FROM public_index))"""
    locked = db.fingerprints(
        [
            "events",
            "requests",
            "delivery_changes",
            "delivery_jobs",
            "delivery_intents",
            "reader_comments",
            "staff_accounts",
        ]
    )
    return json.loads(sql(statement)), sql(locked)


def confirm_public(sql, ids, posts, threads):
    result = sql(f"""SELECT json_build_array(p.id,p.path,p.live,p.published_at,p.updated,v.saved_at,
             w.source_digest,s.sort_time,s.updated,m.images,d.original_count,d.accepting,
             (SELECT count(*) FROM wp_blocks b WHERE b.article_id=p.id),
             EXISTS(SELECT FROM sitemap_news(p.published_at) x WHERE x.id=p.id),
             EXISTS(SELECT FROM sitemap_news(p.published_at+interval '48 hours'-interval '1 microsecond') x WHERE x.id=p.id),
             EXISTS(SELECT FROM sitemap_news(p.published_at+interval '48 hours') x WHERE x.id=p.id),
             EXISTS(SELECT FROM sitemap_news(p.published_at-interval '1 microsecond') x WHERE x.id=p.id),
             EXISTS(SELECT FROM public_index x WHERE x.id=p.id AND x.live=1),
             r.defaults,v.doc,p.doc,g.proof,g.featured,g.picture_hash,g.picture_path,g.picture_width,g.picture_height)
          FROM published p JOIN sitemap_entries s USING(id)
          JOIN versions v ON (v.article_id,v.rev)=(p.id,p.live)
          JOIN wp_imports w ON w.article_id=p.id JOIN wp_sitemap_images m ON m.article_id=p.id
          JOIN wp_effective_search r ON r.article_id=p.id
          LEFT JOIN wp_search_reference g ON g.article_id=p.id
          JOIN discussion_settings d ON d.article_id=p.id WHERE p.id IN ({ids})""")
    got = {row[0]: row for row in map(json.loads, result.splitlines())}
    require(len(got) == len(posts), "Missing public article")
    accepting = {t["article"]: t["open"] for t in threads}
    for p in posts:
        n = p["id"]
        row = got[n]
        start, modified = (datetime.fromisoformat(p[k]) for k in ("published", "modified"))
        updated = max(start, modified)
        require(
            row[:3] == [n, p["path"], 1]
            and [datetime.fromisoformat(row[i]) for i in [3, 4, 5, 7, 8]]
            == [start, updated, modified, modified, updated]
            and row[6] == p["hash"],
            "Identity or effective publication time changed",
        )
        require(
            row[9:18]
            == [p["images"], 0, accepting[n], len(p["doc"]["blocks"]), True, True, False, False, True],
            "Image map, discussion or 48-hour membership mismatch",
        )
        reference = p.get("reference", {})
        defaults = reference.get("defaults", {})
        picture = reference.get("picture") or {}
        require(
            row[18:]
            == [
                defaults,
                p["doc"],
                {**p["doc"], **defaults},
                reference.get("proof"),
                *(picture.get(k) for k in ("featured", "key", "path", "width", "height")),
            ],
            "Unexpected first revision, description or sharing image",
        )


def reader(copy, posts, images, capture, proof, feeds):
    from increment_output import check_pages

    def validate(amp):
        db.run(["node", "tests/amp/info.mjs"], data=json.dumps([amp]).encode(), timeout=45)

    with anonymous(copy) as (sql, get):
        check_pages(sql, get, posts, images, ARCHIVE / "increments" / capture, proof, validate, feeds)


def run(label, capture, proof, feeds=None):
    posts, threads, images, links = inspect(capture, proof)
    labels = tags(capture)
    dump, digest = db.verified_dump(label)
    summary, _ = db.offline_input(dump, digest)
    with db.empty_database() as env:
        target = Replica(env)
        sql = target.sql
        db.restore_database(env, dump, sql)
        tables = set(sql(db.INVENTORY_SQL).splitlines())
        require(
            db.db_digest(sql, tables) == summary, "Restored database does not match recovery receipt"
        )
        db.validate_exclusions(sql, tables)
        print("Verified restored database with restricted role", flush=True)
        # Also accept backups just before the article/video identity columns were added.
        sql((db.BASE / "site/migrations/037_video_schema.sql").read_text())
        verify_tags(sql, labels)
        ids = initial(sql, posts)
        previous = history(target)
        before, locked = state(sql)
        n = len(posts)
        epoch = int(sql("SELECT epoch FROM reader_freshness"))
        # Repeatable dry runs must exercise all stages, including the final
        # discussion check. Induce a failure in that last stage on this copy.
        checkpoint = db.db_digest(sql, tables)
        predicted = apply_bundle(target, posts, threads, images)
        require(predicted[1:] == (n, 0), "Unexpected rollback trial counts")
        initial(sql, posts)
        require(db.db_digest(sql, tables) == checkpoint, "Dry run changed restored state")
        broken = [dict(threads[0], total=1), *threads[1:]]
        with expected_rejection("thread"):
            apply_bundle(target, posts, broken, images, commit=True, expect=(epoch, predicted[0]))
        require(db.db_digest(sql, tables) == checkpoint, "Late rejection leaked data or consumed an ID")
        initial(sql, posts)
        print(
            "Full rollback and late thread rejection left the complete DB and sequences unchanged",
            flush=True,
        )
        with expected_rejection("checkpoint"):
            apply_bundle(target, posts, threads, images, expect=(epoch + 1, predicted[0]))
        print("Conflicting publication checkpoint rejected", flush=True)
        stable = None
        for attempt in range(2):
            guard = None if attempt else (epoch, predicted[0])
            inserted, added, comments = apply_bundle(
                target, posts, threads, images, commit=True, expect=guard
            )
            if not attempt:
                require((inserted, added, comments) == predicted, "Dry run and commit differ")
            require(
                (attempt == 0 or inserted == 0)
                and added == (n if attempt == 0 else 0)
                and comments == 0,
                "Replay changed an earlier insertion",
            )
            if not attempt:
                growth = [n, n, inserted, n, n, n, n]
                expected = [v + d for v, d in zip(before, growth, strict=True)]
            require(
                state(sql) == (expected, locked), "Counts, authors, comments or delivery records changed"
            )
            current = int(sql("SELECT epoch FROM reader_freshness"))
            require(
                current == epoch if attempt else current > epoch,
                "Reader epoch must advance on publication and remain stable on replay",
            )
            epoch = current
            confirm_public(sql, ids, posts, threads)
            protected(target, previous)
            db.require_isolation(sql)
            if not attempt:
                stable = db.db_digest(sql, tables)
            else:
                require(db.db_digest(sql, tables) == stable, "Replay mutated a table or sequence")
            print(
                "Round",
                attempt + 1,
                "new posts",
                added,
                "new attachments",
                inserted,
                "total published",
                expected[0],
                "verified paths",
                len(links),
                flush=True,
            )
        print(
            "Original versions, no dispatch, exact image ordering, 48-hour window and idempotent data OK"
        )
        reader(target, posts, images, capture, proof, feeds)
        db.require_isolation(sql)


def main():
    if not __debug__:
        sys.exit("Checks require Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump", help="Local verified recovery receipt's dump basename")
    parser.add_argument("capture", help="UTC increment directory name")
    parser.add_argument("proof", help="UTC page and XML sample directory name")
    parser.add_argument("--feeds", help="Optional UTC capture of the five public feeds")
    args = parser.parse_args()
    run(args.dump, args.capture, args.proof, args.feeds)


if __name__ == "__main__":
    try:
        main()
    except (TransferError, KeyError, ValueError, TypeError, OSError) as exc:
        sys.exit(
            str(exc)
            if isinstance(exc, TransferError)
            else "Invalid incremental input or isolated database"
        )
