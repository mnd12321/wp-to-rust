"""GET-only XML audit. The complete XML replay uses only the disposable loopback port."""

import argparse
from datetime import datetime
from pathlib import Path
from statistics import median
import sys
from time import monotonic
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from sitemaps import ORIGIN, SAVED, sample, snapshot
from media_http import get


def fetch(path, port):
    body, headers = get(path, port=port)
    assert headers["content-type"].startswith("application/xml")
    return XML.fromstring(body)


def date(v):
    return datetime.fromisoformat(v)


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
    assert len(authors) == (6 if full else 3)
    assert {item.findtext("{*}loc") for item in authors} <= published
    assert max(item.findtext("{*}lastmod") for item in authors) == links[ORIGIN + "/author-sitemap.xml"]
    print(len(authors), "verified author addresses OK")


if __name__ == "__main__":
    main()
