"""Public render exclusion, concurrent withdrawal and diagnostic privacy in a disposable DB."""

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path

from http_check import check, req

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/transfer"))
from target import Target

API = "/api/operations"


def public(path, status=200, **headers):
    c = HTTPConnection("127.0.0.1", 4281, timeout=12)
    try:
        c.request("GET", path, headers=headers)
        res = c.getresponse()
        data = res.read()
        assert res.status == status, (path, res.status, status)
        assert "no-store" in res.getheader("Cache-Control")
        assert "noindex" in res.getheader("X-Robots-Tag")
        rid = uuid.UUID(res.getheader("X-Request-Id"))
        return data, res.getheader("X-Reader-Cache"), str(rid)
    finally:
        c.close()


def main():
    assert __debug__ and os.environ.get("ECON_LOOP_PORT") == "4281"
    t = Target("disposable")

    def report():
        return check("GET", API)

    def control(action, version, status=200):
        return check("POST", API, dict(action=action, version=version), status)

    def metrics():
        return report()["cache"]

    assert metrics()["enabled"]
    suffix = uuid.uuid4().hex[:12]
    title = "발행 확인 " + suffix
    doc = dict(
        title=title,
        author="홍길동",
        category="economy",
        slug="sample-" + suffix,
        tags=["실험"],
        blocks=[dict(kind="paragraph", html="정상 기사")],
    )
    post = check("POST", "/api/articles", req(doc, "publish"))
    path = post["livePath"]
    preview = "/preview/" + str(post["id"]) + "/"
    first = public(path)
    again = public(path)
    assert first[0] == again[0] and title.encode() in again[0]
    assert first[1] == "miss" and again[1] == "hit" and first[2] != again[2]
    amp = public(path + "?amp=1")
    assert amp[1] == "miss" and amp[0] != first[0] and public(path + "?amp=1")[1] == "hit"
    assert public("/")[1] == "miss" and public("/")[1] == "hit"
    before = metrics()["epoch"]
    for i in range(3):
        working = check(
            "POST", "/api/articles", req(dict(doc, title=f"임시 저장 {i} " + suffix), "save")
        )
        assert working["liveVersion"] is None
        assert metrics()["epoch"] == before, "creating a private draft invalidated public HTML"
        assert public(path)[1] == "hit" and public("/")[1] == "hit"
    assert public(path, Cookie="desk=simulated")[1] == "bypass"
    assert public(path + "?other=" + suffix)[1] == "bypass"
    assert public("/?s=" + suffix)[1] == "bypass"

    def xml_reader(address, mime):
        c = HTTPConnection("127.0.0.1", 4281, timeout=10)
        try:
            first = None
            for kind in ("miss", "hit"):
                c.request("GET", address)
                res = c.getresponse()
                data = res.read()
                assert res.status == 200 and res.getheader("X-Reader-Cache") == kind, (address, kind)
                assert res.getheader("Content-Type") == mime + "; charset=utf-8"
                tag = res.getheader("ETag")
                assert tag == 'W/"' + hashlib.sha256(data).hexdigest() + '"'
                if first:
                    assert data == first
                else:
                    first = data
            c.request("GET", address, headers={"If-None-Match": tag})
            not_modified = c.getresponse()
            assert (
                not_modified.status == 304
                and not not_modified.read()
                and not_modified.getheader("ETag") == tag
            )
            assert public(address, Cookie="session=private")[1] == "bypass"
            return data
        finally:
            c.close()

    for feed in ["/feed/", "/feed/atom/", "/feed/csfeed/"]:
        xml_reader(feed, "application/atom+xml" if feed == "/feed/atom/" else "application/rss+xml")
    xml_reader("/post-sitemap1.xml", "application/xml")
    for addr in ["/feed/?amp=1", "/news-sitemap.xml", "/sitemap_index.xml", preview]:
        assert public(addr)[1] == "bypass"
    assert public("/economy/missing-" + suffix + "/", 404)[1] != "hit"
    assert public(path.rstrip("/"), 301)[1] != "hit"
    assert public(path, 403, Host="invalid.test")[1] is None
    assert suffix not in json.dumps(report(), ensure_ascii=False)
    draft = check("POST", "/api/articles", req(dict(doc, title="미발행 " + suffix), "save", post))
    assert public(path)[0] == first[0] and public(path)[1] == "hit"
    assert "미발행".encode() in public(preview)[0]
    assert "미발행".encode() not in public(path)[0]
    renewed = dict(doc, title="새 제목 " + suffix)
    revised = check("POST", "/api/articles", req(renewed, "publish", draft))
    with ThreadPoolExecutor(12) as pool:
        hits = list(pool.map(lambda _: public(path), range(24)))
    assert all(renewed["title"].encode() in data for data, _, _ in hits)
    assert sum(k == "miss" for _, k, _ in hits) == 1
    assert public(path + "?amp=1")[1] == "miss"
    assert renewed["title"].encode() in xml_reader("/feed/", "application/rss+xml")
    assert path.encode() in xml_reader("/post-sitemap1.xml", "application/xml")
    v = metrics()["version"]
    control("disable", v)
    assert not metrics()["enabled"] and public(path)[1] == "bypass"
    control("enable", v, 409)
    control("enable", v + 1)
    assert public(path)[1] == "miss" and public(path)[1] == "hit"
    control("clear", v + 2)
    assert metrics()["entries"] == 0 and public(path)[1] == "miss"
    control("unknown", v + 3, 422)
    # A lost DB connection must never allow a stale memory response.
    t.sql("REVOKE SELECT ON reader_freshness FROM newsroom")
    try:
        assert renewed["title"].encode() not in public(path, 503)[0]
    finally:
        t.sql("GRANT SELECT ON reader_freshness TO newsroom")
    control("clear", v + 3)

    # Pause *after* the public story row has been read. A later request for the
    # withdrawn address must finish before the old renderer is released.
    with (
        ThreadPoolExecutor(2) as pool,
        subprocess.Popen(
            t.command(["site/ops/psql.sh", "-qAt"]),
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as blocker,
    ):
        try:
            blocker.stdin.write(
                "BEGIN; SET LOCAL idle_in_transaction_session_timeout='15s'; LOCK TABLE publisher_identity IN ACCESS EXCLUSIVE MODE; SELECT 1;\n"
            )
            blocker.stdin.flush()
            assert blocker.stdout.readline().strip() == "1"
            old = pool.submit(public, path, 404)
            for _ in range(18):
                if (
                    t.sql(
                        "SELECT count(*) FROM pg_locks WHERE relation='publisher_identity'::regclass AND NOT granted"
                    )
                    != "0"
                ):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("no suspended renderer")
            hidden = check("POST", "/api/articles", req(renewed, "unpublish", revised))
            later = pool.submit(public, path, 404)
            assert renewed["title"].encode() not in later.result(timeout=4)[0]
        finally:
            blocker.communicate("ROLLBACK;\n", timeout=5)
        assert renewed["title"].encode() not in old.result(timeout=5)[0]
    assert public(path, 404)[1] != "hit" and public(path + "?amp=1", 404)[1] != "hit"
    check("POST", "/api/articles", req(doc, "publish", hidden))
    assert title.encode() in public(path)[0]
    # No editor transaction occurs at this deadline. The old home must disappear
    # from memory as soon as the next issue becomes eligible.
    ident = int(post["id"])
    t.sql(f"UPDATE articles SET published_at=now()+interval '2 seconds' WHERE id={ident}")
    assert title.encode() not in public("/")[0]
    assert public("/")[1] == "hit"
    assert title.encode() not in public(path, 404)[0]
    before = metrics()["epoch"]
    for _ in range(32):
        if title.encode() in public("/")[0]:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("publication boundary served a stale home")
    assert metrics()["epoch"] == before and title.encode() in public(path)[0]
    assert public(path)[1] == "hit"
    t.sql(f"BEGIN;UPDATE articles SET published_at=now()+interval '1 day' WHERE id={ident};ROLLBACK")
    assert metrics()["epoch"] == before and public(path)[1] == "hit"
    # Pause each actual execution after the story query. Counting table
    # locks instead races the separate Parse and Bind phases of a query.
    # This temporary view, sequence and the connections are all confined
    # to the disposable integration DB. Even an empty identity has one call.
    fenced = metrics()["fenced"]
    control("clear", metrics()["version"])
    t.sql("""BEGIN;
        ALTER TABLE publisher_identity RENAME TO publisher_identity_fixture;
        CREATE SEQUENCE render_attempt;
        GRANT USAGE ON SEQUENCE render_attempt TO newsroom;
        CREATE VIEW publisher_identity AS SELECT true AS singleton,
            (SELECT profile FROM publisher_identity_fixture WHERE singleton) AS profile
            FROM pg_advisory_xact_lock(714832,nextval('render_attempt')::int);
        GRANT SELECT ON publisher_identity TO newsroom;
        COMMIT""")
    try:
        with (
            ThreadPoolExecutor(1) as pool,
            subprocess.Popen(
                t.command(["site/ops/psql.sh", "-qAt"]),
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            ) as barrier,
        ):

            def sql_line(query):
                barrier.stdin.write(query + ";\n")
                barrier.stdin.flush()
                return barrier.stdout.readline().strip()

            try:
                assert (
                    sql_line("""DO $$ BEGIN FOR i IN 1..5 LOOP
                      PERFORM pg_advisory_lock(714832,i);
                    END LOOP; END $$; SELECT 1""")
                    == "1"
                )
                pending = pool.submit(public, path)
                for i in range(1, 6):
                    until = time.monotonic() + 3
                    while (
                        sql_line(f"""SELECT count(*) FROM pg_locks
                        WHERE locktype='advisory' AND classid=714832 AND objid={i} AND NOT granted""")
                        == "0"
                    ):
                        assert time.monotonic() < until and not pending.done(), (
                            "reader did not pause",
                            i,
                        )
                        time.sleep(0.015)
                    if i < 5:
                        # One commit per ordinary attempt before it can finish.
                        assert sql_line(f"""UPDATE articles SET published_at=published_at-interval '2 ms'
                               WHERE id={ident} RETURNING id""") == str(ident)
                    else:
                        # During fallback a publisher cannot advance the edition
                        # until release. NOWAIT must encounter its shared lock.
                        assert (
                            sql_line("""DO $$ BEGIN
                            PERFORM 1 FROM reader_freshness WHERE singleton FOR UPDATE NOWAIT;
                            RAISE EXCEPTION 'unprotected edition';
                            EXCEPTION WHEN lock_not_available THEN NULL; END $$; SELECT 1""")
                            == "1"
                        )
                    assert sql_line(f"SELECT pg_advisory_unlock(714832,{i})") == "t"
                body, result, _ = pending.result(timeout=6)
                assert title.encode() in body and result == "bypass"
                assert metrics()["fenced"] == fenced + 1
            finally:
                barrier.communicate("", timeout=5)
    finally:
        t.sql("""BEGIN; DROP VIEW publisher_identity;
          ALTER TABLE publisher_identity_fixture RENAME TO publisher_identity;
          DROP SEQUENCE render_attempt; COMMIT""")
    assert public(path)[1] == "miss" and public(path)[1] == "hit"
    stats = report()
    assert 0 < stats["cache"]["bytes"] <= stats["cache"]["limit"]
    assert stats["cache"]["hits"] > 0 and stats["cache"]["misses"] > 0
    assert stats["responses"]["notFound"] >= 3 and stats["responses"]["moved"] >= 1
    assert any(issue["id"] and issue["status"] == 503 for issue in stats["recent"])
    assert suffix not in json.dumps(stats, ensure_ascii=False)
    print(
        "Bounded public render cache, revision fence, in-flight withdrawal, failures, AMP and diagnostics privacy OK"
    )


if __name__ == "__main__":
    main()
