"""Replay Search Console landing URLs and their ordinary/AMP partners over the tunnel only."""

import argparse
import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools/transfer"), str(ROOT / "tests/archive")]
from additions import options
from compare_reference import ARCHIVE, expected_search, projected
from compare_stories import baseline
from landing_urls import LOCAL, ORIGIN, as_path
from search import schema_headline
from story_facts import stamp, words
from verify_public import FORBIDDEN, RETIRED, Head, Target, fetch, posts


def manifest(port, pair=None):
    table = {}
    refs, heads = expected_search("vultr" if port == 4280 else "disposable", pair)
    graphs = {}
    if port == 4280:
        archive = ARCHIVE / "facts-old.jsonl"
        assert archive.is_file() and not archive.is_symlink()
        with archive.open("rb") as src:
            graphs = baseline(map(json.loads, src), heads)
        assert len(graphs) == len(heads) == 10389
    for p in posts():
        decoded = unquote(p["path"], errors="strict")
        assert decoded not in table
        title = schema_headline(projected(p, refs)["doc"])
        if graphs:
            old = graphs[p["id"]]
            assert old["story.headline"] == old["story.name"] == stamp(words(title))
        table[decoded] = (p["path"], title)
    assert len(table) == 10389
    for source in ["page", "author"]:
        tree = ET.parse(LOCAL / "http" / (source + "-sitemap.xml"))
        for row in tree.findall("./{*}url/{*}loc"):
            path, query = as_path(row.text)
            decoded = unquote(path, errors="strict")
            assert not query and decoded not in table
            table[decoded] = (path, None)
    return table


def replay(port, rows):
    with closing(HTTPConnection("127.0.0.1", port, timeout=20)) as conn:
        for ordinal, raw, q, path, title in rows:
            try:
                docs = []
                for query in [q, "" if q else "amp=1"]:
                    html = fetch(conn, raw + ("?" + query if query else ""))
                    amp = bool(query)
                    assert not FORBIDDEN.search(html) and not RETIRED.search(html)
                    assert ("<html amp" in html) == amp
                    head = Head(html)
                    tags = head.tags
                    assert tags["canonical"] == ORIGIN + path and tags["robots"] == "noindex,nofollow"
                    assert html.count('rel="canonical"') == 1
                    assert tags.get("amphtml") == (None if amp else ORIGIN + path + "?amp=1")
                    if title:
                        assert (
                            head.values[0]["@type"] == "NewsArticle"
                            and head.values[0]["headline"] == head.values[0]["name"] == title
                        )
                    docs.append((tags["title"], tags.get("description"), tags.get("og:url")))
                assert docs[0] == docs[1]
            except Exception as e:
                raise RuntimeError(f"Search Console mismatch on row {ordinal}") from e
    return len(rows)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int, choices=[4280, 4281])
    options(parser)
    args = parser.parse_args()
    port = args.port
    assert not args.increment or port == 4280
    Target("vultr" if port == 4280 else "disposable")
    table = manifest(port, args.increment)
    for channel, expected in [("Search", (1000, 2, 3)), ("Discover", (155, 11, 0))]:
        rows = []
        with (LOCAL / "gsc" / f"{channel}-pages.csv").open(encoding="utf-8-sig") as src:
            for ordinal, item in enumerate(csv.reader(src), 1):
                raw, q = as_path(item[0])
                path, title = table[unquote(raw, errors="strict")]
                rows.append((ordinal, raw, q, path, title))
        counts = (len(rows), sum(bool(row[2]) for row in rows), sum(row[4] is None for row in rows))
        assert counts == expected
        with ThreadPoolExecutor(3) as pool:
            total = sum(pool.map(lambda batch: replay(port, batch), [rows[i::3] for i in range(3)]))
        assert total == len(rows)
        print(
            channel,
            total,
            "landings and partners,",
            counts[1],
            "AMP arrivals,",
            counts[2],
            "nonarticles OK",
        )


if __name__ == "__main__":
    main()
