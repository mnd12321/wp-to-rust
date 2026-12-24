"""Validate discovery from the saved index down to each XML response in the private rehearsal."""

import argparse
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from additions import capture, merge_maps, options
from media_http import get
from publication import combined_maps
from sitemaps import ARCHIVE, ORIGIN, SAVED

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
NEWS = "{http://www.google.com/schemas/sitemap-news/0.9}"
VIDEO = "{http://www.google.com/schemas/sitemap-video/1.1}"
IMAGE = "{http://www.google.com/schemas/sitemap-image/1.1}"


def links(index):
    names = [element.findtext(NS + "loc") for element in index]
    assert index.tag == NS + "sitemapindex" and all(element.tag == NS + "sitemap" for element in index)
    assert len(names) == len(set(names))
    assert all(
        re.fullmatch(
            re.escape(ORIGIN) + r"/(?:post|page|news|local|author|video)-sitemap[0-9]*\.xml", link
        )
        for link in names
    )
    return [link.removeprefix(ORIGIN) for link in names]


def check(path, port):
    body, headers = get(path, port=port)
    assert len(body) <= 52428800
    assert headers["content-type"].split(";")[0] == "application/xml"
    assert headers["etag"] == 'W/"' + sha256(body).hexdigest() + '"'
    n, h = get(path, method="HEAD", port=port)
    assert not n and h["etag"] == headers["etag"] and h["content-type"] == headers["content-type"]
    conditional, h = get(path, 304, port=port, **{"If-None-Match": headers["etag"]})
    assert not conditional and h["etag"] == headers["etag"]
    kind = "news" if path.startswith("/news-") else "video" if path.startswith("/video-") else "main"
    assert body.count(b"<?xml-stylesheet") == 1
    assert f'<?xml-stylesheet type="text/css" href="/{kind}-sitemap.css"?>'.encode() in body
    return ET.fromstring(body), parsedate_to_datetime(headers["date"])


def main(port, pair=None):
    assert __debug__
    rows = combined_maps()
    if pair:
        rows = merge_maps(rows, capture(pair)[1])
    names, totals = verify_tree(rows, lambda path: check(path, port), frozen=not pair)
    verify_extras(port, names, totals)


def verify_tree(source, read, *, frozen=False):
    old = links(ET.parse(SAVED / "sitemap_index.xml").getroot())
    incremental = links(ET.parse(ARCHIVE / "public/feed-sitemap_index.xml.xml").getroot())
    index, _ = read("/sitemap_index.xml")
    names = links(index)
    if frozen:
        assert len(old) == 57 and set(names) == set(old) == set(incremental)
    assert set(names) == {f"/post-sitemap{i}.xml" for i in range(1, (len(source) + 200) // 201 + 1)} | {
        "/page-sitemap.xml",
        "/author-sitemap.xml",
        "/local-sitemap.xml",
        "/video-sitemap.xml",
        "/news-sitemap.xml",
    }
    updated = {
        ORIGIN + p["path"]: max(
            datetime.fromisoformat(p["published"]), datetime.fromisoformat(p["modified"])
        )
        for p in source
    }
    groups = {}
    totals = Counter()
    for name, record in zip(names, index, strict=True):
        body, now = read(name)
        assert (
            body.tag == NS + "urlset"
            and len(body) <= 50000
            and all(row.tag == NS + "url" for row in body)
        )
        group = name[1:].split("-")[0]
        seen = groups.setdefault(group, set())
        for node in body:
            loc = node.findtext(NS + "loc")
            assert loc.startswith(ORIGIN + "/") and loc not in seen and "#" not in loc and "?" not in loc
            assert len(loc) < 2048 and len(node.findall(NS + "loc")) == 1
            seen.add(loc)
            if group == "news":
                news = node.find(NEWS + "news")
                assert (
                    loc in updated
                    and now - timedelta(hours=48)
                    < datetime.fromisoformat(news.findtext(NEWS + "publication_date"))
                    <= now
                )
            elif group == "video":
                assert node.find(VIDEO + "video") is not None and loc in updated
            elif group == "post":
                photos = node.findall(IMAGE + "image")
                assert len(photos) <= 1000
                totals["images"] += len(photos)
        latest = record.findtext(NS + "lastmod")
        if group == "news":
            assert len(body) <= 1000
            assert record.find(NS + "lastmod") is None
        else:
            assert datetime.fromisoformat(latest).utcoffset() == timedelta(0)
        totals[group] += len(body)
    assert groups["post"] == set(updated) | {ORIGIN + "/"}
    assert groups["local"] == {ORIGIN + "/locations.kml"}
    assert groups["page"] & groups["post"] == {ORIGIN + "/"}
    assert groups["author"].isdisjoint(groups["post"] | groups["page"])
    assert totals["page"] == 7 and totals["author"] == 11 and totals["video"] == 3
    return names, totals


def verify_extras(port, names, totals):
    for kind in ["main", "video", "news"]:
        path = f"/{kind}-sitemap.css"
        css, h = get(path, port=port)
        assert h["content-type"] == "text/css; charset=utf-8"
        assert h["etag"] == 'W/"' + sha256(css).hexdigest() + '"'
        assert b"@namespace s " in css and b"@import" not in css
        assert ("최근 48시간" in css.decode()) == (kind == "news")
        get(path, 304, port=port, **{"If-None-Match": h["etag"]})
        xsl, h = get(f"/{kind}-sitemap.xsl", port=port)
        assert h["content-type"].startswith("text/xsl") and ET.fromstring(xsl).tag in (
            "{http://www.w3.org/1999/XSL/Transform}stylesheet",
            "{http://www.w3.org/1999/XSL/Transform}transform",
        )
    for name in [
        "post-sitemap0",
        "post-sitemap01",
        f"post-sitemap{1 + sum(n.startswith('/post-sitemap') for n in names)}",
        "news-sitemap1",
        "news-sitemap2",
        "news-sitemap01",
    ]:
        get("/" + name + ".xml", 404, port=port)
    print(
        "Index and",
        len(names),
        "children matched. GET, HEAD, 304, 404, namespaces, UTC, discovery, 3 CSS and 3 legacy XSL files OK.",
    )
    print("Index totals", dict(totals))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("port", type=int, choices=[4280, 4281])
    options(cli)
    args = cli.parse_args()
    main(args.port, args.increment)
