"""News XML limits, date boundaries and publication visibility on the disposable DB only."""

from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as XML

from http_check import check
from sitemap_check import ORIGIN, Target, addresses

ROOT = "/news-sitemap.xml"
NEXT = "/news-sitemap2.xml"
NS = "{http://www.google.com/schemas/sitemap-news/0.9}"


def listing(path):
    rows = XML.fromstring(check("GET", path))
    assert rows.tag == "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset"
    found = []
    for node in rows:
        url = node.findtext("{*}loc")
        assert url.startswith(ORIGIN + "/car/test-news-")
        number = int(url.split("-")[-1][:-1])
        news = node.find(NS + "news")
        publication = news.find(NS + "publication")
        assert publication.findtext(NS + "language") == "ko"
        assert publication.findtext(NS + "name") == "이콘밍글"
        assert news.findtext(NS + "title") == f"테스트 {number} <한국> & 세계"
        assert news.findtext(NS + "publication_date").endswith("+00:00")
        found.append((number, datetime.fromisoformat(news.findtext(NS + "publication_date"))))
    return found


def archive_boundaries(db, first):
    # Reuse five synthetic news rows and restore them for the later XML controls.
    from reader_check import page

    times = {
        3001: "2023-12-31 14:59:59.999999+00",
        3002: "2023-12-31 15:00:00+00",
        3003: "2024-02-28 15:00:00+00",
        3004: "2024-02-29 14:59:59.999999+00",
        3005: "2024-02-29 15:00:00+00",
    }

    def assign(rows):
        data = ",".join(f"({key},timestamptz '{value}')" for key, value in rows.items())
        assert set(rows) == set(times)
        db.sql(f"UPDATE articles SET published_at=x.t FROM (VALUES {data}) AS x(k,t) WHERE id=x.k")

    before = {n: when.isoformat() for n, when in first if n in times}
    assign(times)
    try:
        for path, numbers in [
            ("/2023/", [3001]),
            ("/2024/", [3005, 3004, 3003, 3002]),
            ("/2024/01/01/", [3002]),
            ("/2024/02/", [3004, 3003]),
            ("/2024/02/29/", [3004, 3003]),
            ("/2024/03/01/", [3005]),
        ]:
            for suffix in ("", "?amp=1"):
                found = page(path + suffix).stories()
                assert [address.split("?")[0] for address in found] == [
                    f"/car/test-news-{n}/" for n in numbers
                ]
        for address in [
            "/0000/",
            "/2024/00/",
            "/2023/02/29/",
            "/2024/02/28/",
            "/2024/2/",
            "/2024/02/29/page/2/",
            "/9999/12/31/",
        ]:
            check("GET", address, status=404)
    finally:
        assign(before)
    assert listing(ROOT) == first
    print("Seoul archive year, month, leap day, microsecond boundaries, AMP and 404 OK")


def main():
    db = Target("disposable")
    db.sql("""
    BEGIN;
    UPDATE articles SET published_at=now()-interval '3 days' WHERE published_at IS NOT NULL;
    INSERT INTO articles(id,live_path,published_at)
       SELECT i,'/car/test-news-'||i||'/',
       CASE i WHEN 3000 THEN now()-interval '47 hours 59 minutes'
              WHEN 4001 THEN now()-interval '48 hours 1 minute'
              WHEN 4002 THEN now()+interval '1 hour'
              WHEN 4003 THEN now()-interval '2 hours'
              WHEN 4004 THEN now()-interval '3 hours'
              WHEN 4005 THEN now()-interval '5 hours'
              WHEN 3001 THEN date_trunc('day',now(),'Asia/Seoul')-interval '1 second'
              ELSE date_trunc('day',now(),'Asia/Seoul') END
       FROM generate_series(3000,4005) AS i;
    INSERT INTO versions(article_id,rev,doc,action)
       SELECT i,1,jsonb_build_object('title','테스트 '||i||' <한국> & 세계','author','테스트 기자',
        'category','car','slug','test-news-'||i,'blocks',jsonb_build_array()),'import'
       FROM generate_series(3000,4005) AS i;
    UPDATE articles SET head=1 WHERE id BETWEEN 3000 AND 4005;
    UPDATE articles SET live=1 WHERE id IN (4001,4002);
    UPDATE articles SET planned=1,due=now()+interval '1 day' WHERE id=4003;
    UPDATE articles SET in_trash=true WHERE id=4004;
    COMMIT;
    """)
    assert not listing(ROOT)
    for address in (
        "/",
        "/?amp=1",
        "/category/car/",
        "/post-sitemap1.xml",
        "/feed/",
        "/feed/csfeed/",
        "/feed/atom/",
        "/category/car/feed/",
    ):
        assert b"test-news-4002" not in check("GET", address), address
    check("GET", "/?p=4002", status=404)
    check("GET", "/api/distribution/4002", status=404)
    links = dict(addresses("/sitemap_index.xml"))
    assert ORIGIN + ROOT in links and links[ORIGIN + ROOT] is None and ORIGIN + NEXT not in links
    check("GET", NEXT, status=404)
    db.sql("UPDATE articles SET live=1 WHERE id BETWEEN 3001 AND 4000")
    first = listing(ROOT)
    assert [n for n, at in first] == list(range(4000, 3000, -1))
    midnight = first[-2][1]
    assert midnight.astimezone(timezone(timedelta(hours=9))).strftime("%H%M%S") == "000000"
    assert first[-1][1] == midnight - timedelta(seconds=1)
    assert ORIGIN + NEXT not in dict(addresses("/sitemap_index.xml"))
    db.sql("UPDATE articles SET live=1 WHERE id=3000")
    links = dict(addresses("/sitemap_index.xml"))
    assert links[ORIGIN + ROOT] and links[ORIGIN + NEXT]
    assert listing(ROOT) == first
    second = listing(NEXT)
    assert len(second) == 1 and second[0][0] == 3000
    for name in ("0", "01", "1", "+2", "3", "-2", "9999999999999999", "2.xml"):
        check("GET", f"/news-sitemap{name}.xml", status=404)
    db.sql("UPDATE articles SET published_at=now()-interval '48 hours' WHERE id=3000")
    check("GET", NEXT, status=404)
    assert ORIGIN + NEXT not in dict(addresses("/sitemap_index.xml"))
    archive_boundaries(db, first)
    print("News 0, 1000, 1001, KST midnight, title escaping, expiry, scheduled, hidden and future OK")


if __name__ == "__main__":
    main()
