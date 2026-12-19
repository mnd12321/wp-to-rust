"""GET-only XML audit. The complete XML replay uses only the disposable loopback port."""

import argparse
from datetime import datetime
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
from statistics import median
import sys
from time import monotonic
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from sitemaps import ORIGIN, SAVED, sample, snapshot
from media_http import get
from target import Target


def fetch(path, port):
    body, headers = get(path, port=port)
    assert headers["content-type"].startswith("application/xml")
    return XML.fromstring(body)


def date(v):
    return datetime.fromisoformat(v)


def audit_news():
    # Recreate the date of the captured sitemap index without overriding the HTTP clock.
    headers = (SAVED / "sitemap_index.xml.headers").read_text().splitlines()
    at = parsedate_to_datetime(
        next(h.split(": ", 1)[1] for h in headers if h.lower().startswith("date: "))
    )
    assert at.tzinfo is not None
    rows = (
        Target("disposable")
        .sql(f"""
      SET ROLE newsroom;
      SELECT json_build_array(s.path,s.published_at,v.doc->>'title')
        FROM sitemap_news('{at.isoformat()}'::timestamptz) s
        JOIN versions v ON (v.article_id,v.rev)=(s.id,s.live)
        ORDER BY s.published_at DESC,s.id DESC;
    """)
        .splitlines()
    )
    nodes = list(XML.parse(SAVED / "news-sitemap.xml").getroot())
    assert len(nodes) == len(rows) > 0
    for node, row in zip(nodes, rows, strict=True):
        path, published, title = json.loads(row)
        assert node.findtext("{*}loc") == ORIGIN + path
        story = node.find("{*}news")
        assert date(story.findtext("{*}publication_date")) == date(published)
        assert story.findtext("{*}title") == title
        assert story.findtext("{*}publication/{*}name") == "이콘밍글"
        assert story.findtext("{*}publication/{*}language") == "ko"
    print(len(nodes), "archived news publication dates, titles and canonical URLs OK")


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sample", "archive"])
    parser.add_argument("port", type=int, choices=[4280, 4281])
    args = parser.parse_args()
    port = args.port
    full = args.mode == "archive"
    assert not full or port == 4281
    rows = snapshot()
    if not full:
        rows = sample(rows)
    index = fetch("/sitemap_index.xml", port)
    links = {k.findtext("{*}loc"): k.findtext("{*}lastmod") for k in index}
    assert len(links) == len(index)
    names = [url.removeprefix(ORIGIN) for url in links if url.startswith(ORIGIN + "/post-sitemap")]
    assert len(names) == (len(rows) + 200) // 201
    offsets = []
    dates = []
    images = 0
    recent = max(max(date(p["published"]), date(p["modified"])) for p in rows)
    for n, path in enumerate(names, 1):
        assert path == f"/post-sitemap{n}.xml"
        start = monotonic()
        doc = list(fetch(path, port))
        offsets.append(round((monotonic() - start) * 1000))
        assert date(links[ORIGIN + path]) == max(date(node.findtext("{*}lastmod")) for node in doc)
        if n == 1:
            home = doc.pop(0)
            assert (
                home.findtext("{*}loc") == ORIGIN + "/" and date(home.findtext("{*}lastmod")) == recent
            )
        batch = rows[(n - 1) * 201 : n * 201]
        for expected, item in zip(batch, doc, strict=True):
            assert item.findtext("{*}loc") == ORIGIN + expected["path"]
            at = item.findtext("{*}lastmod")
            assert at.endswith("+00:00") and date(at) == max(
                date(expected["published"]), date(expected["modified"])
            )
            dates.append(at)
            addresses = [photo.findtext("{*}loc") for photo in item.findall("{*}image")]
            assert addresses == [ORIGIN + path for path in expected["images"]], (
                "Image address changed",
                expected["id"],
            )
            if not full:
                for url in addresses:
                    assert not get(url.removeprefix(ORIGIN), method="HEAD", port=port)[0]
            images += len(addresses)
    assert len(dates) == len(rows)
    print(
        f"{len(names)} post maps, {len(rows)} ordered URLs + home, {images} exact image references and UTC dates OK"
    )
    print(f"GET XML median {median(offsets)}ms, max {max(offsets)}ms")
    authors = list(fetch("/author-sitemap.xml", port))
    published = {item.findtext("{*}loc") for item in XML.parse(SAVED / "author-sitemap.xml").getroot()}
    assert len(authors) == (11 if full else 3)
    assert {item.findtext("{*}loc") for item in authors} <= published
    assert max(item.findtext("{*}lastmod") for item in authors) == links[ORIGIN + "/author-sitemap.xml"]
    print(len(authors), "verified author addresses OK")
    if full:
        audit_news()


if __name__ == "__main__":
    main()
