"""GET-only checks of a protected snapshot and its loopback rehearsal."""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from statistics import median
from time import monotonic
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from additions import capture, merge_maps, options
from media_http import get
from publication import combined_maps, posts
from sitemaps import ARCHIVE, ORIGIN, SAVED, sample, snapshot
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


def compare_news(rows, source, nodes, at):
    expected = sorted(
        (p for p in rows if at - timedelta(hours=48) < date(p["published"]) <= at),
        key=lambda p: (date(p["published"]), p["id"]),
        reverse=True,
    )
    for node, row in zip(nodes, expected, strict=True):
        assert node.findtext("{*}loc") == ORIGIN + row["path"]
        news = node.find("{*}news")
        assert date(news.findtext("{*}publication_date")) == date(row["published"])
        assert news.findtext("{*}title") == source[row["id"]]
        assert news.findtext("{*}publication/{*}name") == "이콘밍글"
        assert news.findtext("{*}publication/{*}language") == "ko"


def current_news(rows, port, extra=None):
    source = {article["id"]: article["doc"]["title"] for article in posts()}

    file = ARCHIVE / "public/feed-news-sitemap.xml.xml"
    evidence = XML.parse(file).getroot()
    # The capture date is preserved separately from the clock used by the running server.
    at = datetime.fromtimestamp(file.stat().st_mtime, timezone.utc)
    compare_news(rows, source, evidence, at)
    if extra:
        rows = merge_maps(rows, extra)
        source.update({p["id"]: p["doc"]["title"] for p in extra})
    index = fetch("/sitemap_index.xml", port)
    names = [
        i.findtext("{*}loc").removeprefix(ORIGIN)
        for i in index
        if i.findtext("{*}loc").startswith(ORIGIN + "/news-sitemap")
    ]
    assert names and names[0] == "/news-sitemap.xml"
    nodes = []
    for n, name in enumerate(names, 1):
        assert n == 1 or name == f"/news-sitemap{n}.xml"
        body, headers = get(name, port=port)
        shard = XML.fromstring(body)
        assert len(shard) <= 1000
        nodes.extend(shard)
    compare_news(rows, source, nodes, parsedate_to_datetime(headers["date"]))
    print(
        len(evidence),
        "saved news and",
        len(nodes),
        "current 48h news URLs, titles, timestamps and publisher OK",
    )


def verify_maps(rows, read, *, verify_photo=None, measure=False):
    index = read("/sitemap_index.xml")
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
        doc = list(read(path))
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
            if verify_photo:
                for url in addresses:
                    verify_photo(url.removeprefix(ORIGIN))
            images += len(addresses)
    assert len(dates) == len(rows)
    print(
        f"{len(names)} post maps, {len(rows)} ordered URLs + home, {images} exact image references and UTC dates OK"
    )
    if measure:
        print(f"GET XML median {median(offsets)}ms, max {max(offsets)}ms")
    authors = list(read("/author-sitemap.xml"))
    published = {item.findtext("{*}loc") for item in XML.parse(SAVED / "author-sitemap.xml").getroot()}
    assert len(authors) == (11 if verify_photo is None else 3)
    assert {item.findtext("{*}loc") for item in authors} <= published
    assert max(item.findtext("{*}lastmod") for item in authors) == links[ORIGIN + "/author-sitemap.xml"]
    print(len(authors), "verified author addresses OK")


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sample", "archive", "combined"])
    parser.add_argument("port", type=int, choices=[4280, 4281])
    options(parser)
    args = parser.parse_args()
    if args.increment and args.mode != "combined":
        parser.error("--increment requires combined")
    extra = capture(args.increment)[1] if args.increment else []
    port = args.port
    full = args.mode != "sample"
    assert args.mode != "archive" or port == 4281
    rows = combined_maps() if args.mode == "combined" else snapshot()
    if not full:
        rows = sample(rows)

    def photo(path):
        assert not get(path, method="HEAD", port=port)[0]

    verify_maps(
        merge_maps(rows, extra) if extra else rows,
        lambda path: fetch(path, port),
        verify_photo=None if full else photo,
        measure=True,
    )
    if args.mode == "combined":
        current_news(rows, port, extra)
    elif full:
        audit_news()


if __name__ == "__main__":
    main()
