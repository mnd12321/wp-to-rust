"""Compare saved public feed identity, timestamps and ordering at the frozen snapshot."""

from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
import sys
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tests/dev"))
from media_http import get


def extract(doc, kind):
    if kind == "atom":
        return [
            (
                row.findtext("{*}id"),
                row.find("{*}link").attrib["href"],
                datetime.fromisoformat(row.findtext("{*}published")),
                row.findtext("{*}author/{*}name"),
                row.findtext("{*}title"),
            )
            for row in doc.findall("{*}entry")
        ]
    return [
        (
            row.findtext("guid"),
            row.findtext("link"),
            parsedate_to_datetime(row.findtext("pubDate")),
            row.findtext("{*}creator"),
            row.findtext("title"),
        )
        for row in doc.findall("channel/item")
    ]


def main():
    assert get("/feed", status=301)[1]["location"] == "/feed/"
    for name, path in [
        ("feed", "/feed/"),
        ("atom", "/feed/atom/"),
        ("csfeed", "/feed/csfeed/"),
        ("mdfeed", "/feed/mdfeed/"),
    ]:
        expected = extract(XML.parse(BASE / ".local/http" / (name + ".body")).getroot(), name)
        body, headers = get(path)
        assert headers["content-type"].startswith(
            "application/atom+xml" if name == "atom" else "application/rss+xml"
        )
        doc = XML.fromstring(body)
        published = extract(doc, name)
        assert len(published) == len(expected) == (0 if name == "mdfeed" else 50)
        assert len({guid for guid, *_ in published}) == len(published)
        for actual, reference in zip(published, expected, strict=True):
            for key, left, right in zip(
                ("GUID", "URL", "publication", "author", "title"), actual, reference, strict=True
            ):
                assert left == right, (name, key)
        assert not any(
            term in body for term in [b"<script", b"[econ_ad", b"adsbygoogle", b"googletagmanager.com"]
        )
        print(name, len(published), "saved GUIDs, order, URLs, titles, dates and bylines OK")
    for path in ("/category/car/feed/", "/category/economy/feed/", "/category/car/feed/atom/"):
        result = XML.fromstring(get(path)[0])
        posts = extract(result, "atom" if "atom" in path else "feed")
        assert len(posts) == 50
    print("Category feed counts OK")


if __name__ == "__main__":
    main()
