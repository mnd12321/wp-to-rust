"""Sitemap paging and visibility against a disposable database only."""

from datetime import datetime
from pathlib import Path
import sys
from xml.etree import ElementTree as XML

from http_check import check, req

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target

ORIGIN = "https://econmingle.com"


def addresses(path):
    doc = XML.fromstring(check("GET", path))
    assert doc.tag in (
        "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset",
        "{http://www.sitemaps.org/schemas/sitemap/0.9}sitemapindex",
    )
    return [(row.findtext("{*}loc"), row.findtext("{*}lastmod")) for row in doc]


def main():
    db = Target("disposable")
    links = dict(addresses("/sitemap_index.xml"))
    assert ORIGIN + "/author-sitemap.xml" in links
    assert dict(addresses("/author-sitemap.xml")).keys() == {ORIGIN + "/author/check-beat/"}
    assert {k for k, v in links.items() if not v} == {ORIGIN + "/news-sitemap.xml"}
    # Include many posts whose publication order differs from their raw modification order.
    db.sql("""
    BEGIN;
    INSERT INTO reader_authors(path,byline) VALUES('/author/dormant/','미발행');
    INSERT INTO articles(id,live_path,published_at)
       SELECT i,'/car/check-map-'||i||'/',now()-i*interval '1 day' FROM generate_series(1000,1405) AS i;
    INSERT INTO versions(article_id,rev,doc,saved_at,action)
       SELECT i,1,jsonb_build_object('title','테스트','author','테스트 기자','category','car','slug','check-map-'||i,
              'blocks',jsonb_build_array(jsonb_build_object('kind','paragraph','html','확인용'))),
         '2021-01-01 01:02:03+00'::timestamptz+(i-1000)*interval '10 seconds','import'
       FROM generate_series(1000,1405) AS i;
    UPDATE articles SET live=1,head=1 WHERE id BETWEEN 1000 AND 1405;
    COMMIT;
    """)
    expected = db.sql(
        "SELECT p.path FROM published p JOIN versions v ON (v.article_id,v.rev)=(p.id,p.live) ORDER BY v.saved_at DESC,p.id DESC"
    ).splitlines()
    assert len(expected) > 402
    links = dict(addresses("/sitemap_index.xml"))
    all_paths = []
    for n in [1, 2, 3]:
        name = f"/post-sitemap{n}.xml"
        chunk = addresses(name)
        assert len(chunk) == (202 if n == 1 else 201 if n == 2 else len(expected) - 402)
        assert datetime.fromisoformat(links[ORIGIN + name]) == max(
            datetime.fromisoformat(row[1]) for row in chunk
        )
        all_paths += [path.removeprefix(ORIGIN) for path, last in chunk]
    assert all_paths == ["/"] + expected
    assert dict(addresses("/author-sitemap.xml")).keys() == {ORIGIN + "/author/check-beat/"}
    for bad in [
        "/post-sitemap0.xml",
        "/post-sitemap01.xml",
        "/post-sitemap+1.xml",
        "/post-sitemap4.xml",
        "/post-sitemap9223372036854775807.xml",
    ]:
        check("GET", bad, status=404)
    news = XML.fromstring(check("GET", "/news-sitemap.xml"))
    assert 0 < len(news) <= 1000
    assert all("/car/check-map-" not in node.findtext("{*}loc") for node in news)
    assert all(node.findtext("{*}news/{*}publication_date").endswith("+00:00") for node in news)
    before = addresses("/post-sitemap1.xml")
    post = check("GET", "/api/articles/1405")
    changed = check("POST", "/api/articles", req(dict(post["doc"], slug="not-on-sitemap"), post=post))
    assert changed["version"] > 1 and addresses("/post-sitemap1.xml") == before
    print("Sitemap order, 201-post boundaries, lastmod, author, news and draft isolation OK")


if __name__ == "__main__":
    main()
