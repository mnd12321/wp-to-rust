"""Faults and public route changes, exclusively in a disposable development DB."""

import json
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from http_check import check, png, req, upload

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target

URL = "/api/delivery"


def main():
    assert os.environ.get("ECON_LOOP_PORT") == "4281" and __debug__
    t = Target("disposable")
    sql = t.sql
    assert check("GET", URL)["rehearsal"] is True
    assert (
        sql(
            "SELECT count(*) FROM delivery_changes d JOIN wp_imports i ON i.article_id=d.subject WHERE d.cause='published' AND d.revision=1"
        )
        == "0"
    )
    unique = uuid.uuid4().hex[:10]
    a, b = "route-a-" + unique, "route-b-" + unique
    p, q = f"/car/{a}/", f"/economy/{b}/"
    image = upload(png(128), name="mock.png")
    original = dict(
        title="송출 시험",
        author="검증 기자",
        category="car",
        tags=["시장 동향"],
        slug=a,
        featured=image["id"],
        blocks=[dict(kind="paragraph", html="본문")],
    )
    other = check(
        "POST",
        "/api/articles",
        req(dict(original, slug="paired-" + unique, title="관련 기사 시험", featured=None), "publish"),
    )
    companion = other["livePath"]
    post = check("POST", "/api/articles", req(original))
    ident = int(post["id"])

    def recorded():
        return int(
            sql(
                f"SELECT count(*) FROM delivery_changes WHERE subject={ident} AND cause IN ('published','withdrawn')"
            )
        )

    assert recorded() == 0
    assert not check("GET", URL + "?state=unknown", status=422).get("items")
    publish = req(original, "publish", post)
    with ThreadPoolExecutor(2) as workers:
        x, y = workers.map(lambda _: check("POST", "/api/articles", publish), range(2))
    assert x == y and recorded() == 1
    assert p.encode() in check("GET", companion)

    def paths(edition, sink="purge", reason="published", subject=ident):
        return set(
            sql(f"""SELECT j.path FROM delivery_jobs j JOIN delivery_intents i ON i.job_id=j.id
        JOIN delivery_changes c ON i.change_id=c.id WHERE subject={int(subject)} AND c.revision={int(edition)}
        AND c.cause='{reason}' AND j.endpoint='{sink}'""").splitlines()
        )

    assert paths(2, "indexnow") == {p}
    purge = paths(2)
    assert {
        "/",
        "/?amp=1",
        p,
        p + "?amp=1",
        p + "feed/atom/",
        "/feed/",
        "/feed/atom/",
        "/category/car/",
        "/sitemap_index.xml",
        "/news-sitemap.xml",
        "/post-sitemap1.xml",
        "/author-sitemap.xml",
        "/feed/csfeed/",
        "/feed/mdfeed/",
    } <= purge
    assert any(path.startswith("/tag/") for path in purge)
    assert not any(w in path for path in purge for w in ["preview", "/api/", "desk"])
    draft = check("POST", "/api/articles", req(dict(original, slug="nonpublic-test"), "save", x))
    assert recorded() == 1
    revised = dict(original, slug=b, category="economy", tags=["금융"])
    y = check("POST", "/api/articles", req(revised, "publish", draft))
    assert paths(y["version"], "indexnow") == {p, q}
    assert purge <= paths(y["version"]) and {q, q + "?amp=1", "/category/economy/"} <= paths(
        y["version"]
    )
    assert check("GET", p, status=301) == q
    assert check("GET", p + "?amp=1", status=301) == q + "?amp=1"
    z = check("POST", "/api/articles", req(original, "publish", y))
    assert check("GET", q, status=301) == p and check("GET", p)
    assert paths(z["version"], "indexnow") == {p, q}
    assert recorded() == 3
    f = check(
        "POST",
        f"/api/distribution/{ident}",
        dict(version=0, live=z["version"], mode="remove", headline=""),
    )
    assert "/feed/csfeed/" in paths(f["version"], reason="feed")
    assert not paths(f["version"], "indexnow", "feed")

    check(
        "PUT",
        f"/api/media/{image['id']}",
        dict(version=image["version"], alt="설명", caption="촬영", credit="", description=""),
    )
    assert p in paths(image["version"] + 1, reason="media", subject=image["id"])
    # The test-only trigger rejects a specific mock receipt. A purge must still succeed.
    sql(f"""CREATE FUNCTION reject_test_receipt() RETURNS trigger LANGUAGE plpgsql AS
        $$BEGIN IF NEW.result='captured' AND EXISTS(SELECT FROM delivery_jobs WHERE id=NEW.job_id AND endpoint='indexnow' AND path='{p}') THEN
         RAISE EXCEPTION 'test only'; END IF; RETURN NEW; END$$;
        CREATE TRIGGER reject_receipt BEFORE INSERT ON delivery_attempts FOR EACH ROW EXECUTE FUNCTION reject_test_receipt();""")

    def job(kind="indexnow"):
        return json.loads(
            sql(f"SELECT row_to_json(j) FROM delivery_jobs j WHERE endpoint='{kind}' AND path='{p}'")
        )

    def await_state(state, kind="indexnow", attempts=1):
        for _ in range(90):
            item = job(kind)
            if item["state"] == state and item["attempts"] >= attempts:
                return item
            time.sleep(0.25)
        raise AssertionError((item["state"], item["attempts"], state))

    try:
        hidden = check("POST", "/api/articles", req(original, "unpublish", z))
        assert p in paths(hidden["version"], reason="withdrawn") and paths(
            hidden["version"], "indexnow", "withdrawn"
        ) == {p}
        assert check("GET", p, status=404) and check("GET", q, status=404)
        for path in (
            "/",
            "/?amp=1",
            "/feed/",
            "/feed/atom/",
            "/feed/csfeed/",
            "/category/car/",
            "/post-sitemap1.xml",
            companion,
            companion + "?amp=1",
            "/news-sitemap.xml",
        ):
            assert p.encode() not in check("GET", path), path
        failed = await_state("retry")
        assert failed["attempts"] == 1 and failed["generation"] >= 4
        successful = await_state("captured", "purge")
        assert successful["attempts"] == 1
        for attempt in (2, 3):
            sql(f"UPDATE delivery_jobs SET due=now() WHERE id={failed['id']} AND state='retry'")
            failed = await_state("retry" if attempt < 3 else "failed", attempts=attempt)
        assert any(r["id"] == failed["id"] for r in check("GET", URL + "?state=failed")["items"])
    finally:
        sql("DROP TRIGGER reject_receipt ON delivery_attempts; DROP FUNCTION reject_test_receipt()")
    retry = URL + "/" + str(failed["id"])
    payload = dict(generation=failed["generation"], attempts=3)
    check("POST", retry, dict(payload, generation=1), 409)
    check("POST", retry, payload)
    check("POST", retry, payload, 409)
    await_state("captured", attempts=4)
    assert (
        sql(
            "SELECT count(*) FROM (SELECT generation,job_id FROM delivery_attempts WHERE result='captured' GROUP BY 1,2 HAVING count(*)>1) z"
        )
        == "0"
    )
    # A failed transaction cannot advance the live article or leave work to dispatch.
    before = recorded()
    sql(f"""CREATE FUNCTION reject_change() RETURNS trigger LANGUAGE plpgsql AS
        $$BEGIN IF NEW.subject={ident} THEN RAISE EXCEPTION 'unavailable'; END IF; RETURN NEW; END$$;
        CREATE TRIGGER reject_record BEFORE INSERT ON delivery_changes FOR EACH ROW EXECUTE FUNCTION reject_change()""")
    again = req(original, "publish", hidden)
    try:
        check("POST", "/api/articles", again, status=503)
        check("GET", p, status=404)
        assert recorded() == before
        assert check("GET", f"/api/articles/{ident}")["version"] == hidden["version"]
    finally:
        sql("DROP TRIGGER reject_record ON delivery_changes; DROP FUNCTION reject_change()")
    restored = check("POST", "/api/articles", again)
    assert recorded() == before + 1 and restored["version"] == hidden["version"] + 1
    assert check("GET", p)
    assert check("GET", q, status=301) == p
    assert sql("SELECT count(*) FROM delivery_jobs WHERE path LIKE '%nonpublic-test%'") == "0"
    print(
        "Mock purge, index notices, path reversal, feed changes, independent retry and atomic rollback OK"
    )


if __name__ == "__main__":
    main()
