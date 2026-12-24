"""Compare saved public feed identity, timestamps and ordering at the frozen snapshot."""

import argparse
import re
import sys
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tests/dev"))
from additions import capture, feed_folder, options
from media_http import get as request
from snapshot_diff import local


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


def verify_content(before, after, mode):
    """Canonicalize escaped text and the old first-item missing caption separator only."""
    atom = mode == "atom"
    getrows = lambda doc: doc.findall("{*}entry" if atom else "channel/item")
    originals, targets = map(getrows, [before, after])

    def normalize(text):
        return " ".join(unescape(text).translate(str.maketrans("‘’“”", "''\"\"")).split())

    def urls(body, tag, attr):
        return [
            unquote(unescape(v))
            for v in re.findall("<" + tag + r"\b[^>]*?\b" + attr + r'="([^"]+)"', body)
        ]

    def summary(entry):
        value = entry.findtext("{*}summary" if atom else "description")
        text, link = value.split('<p class="read-more-container">')
        assert link.endswith(">Read more</a></p>")
        return normalize(text).removesuffix(" ..."), urls(link, "a", "href")

    def categories(entry):
        return [c.get("term") if atom else c.text for c in entry.findall("{*}category")]

    for index, (o, n) in enumerate(zip(originals, targets, strict=True)):
        assert categories(o) == categories(n), (mode, index, "ordered categories")
        contents = [entry.findtext("{*}content" if atom else "{*}encoded") for entry in (o, n)]
        for tag, attr in [("img", "src"), ("a", "href")]:
            assert urls(contents[0], tag, attr) == urls(contents[1], tag, attr), (mode, index, tag)
        assert normalize(re.sub(r"<[^>]*>", " ", contents[0].split("<figure")[0])) == normalize(
            re.sub(r"<[^>]*>", " ", contents[1].split("<figure")[0])
        )
        expected, links = summary(o)
        actual, linked = summary(n)
        assert linked == links and len(linked) == 1
        if expected != actual:
            assert index == 0 and not mode == "csfeed"
            assert (
                expected.replace(" ", "").startswith(actual.replace(" ", ""))
                and len(expected) - len(actual) <= 5
            )
        if atom:
            assert (
                n.find("{*}content").attrib["{http://www.w3.org/XML/1998/namespace}base"]
                == n.find("{*}link").attrib["href"]
            )
            assert [i.attrib for i in o.findall("{*}link")] == [i.attrib for i in n.findall("{*}link")]
            assert n.findtext("{*}total") == o.findtext("{*}total")
            assert datetime.fromisoformat(n.findtext("{*}updated")) == datetime.fromisoformat(
                o.findtext("{*}updated")
            )
            assert [c.attrib for c in n.findall("{*}category")] == [
                c.attrib for c in o.findall("{*}category")
            ]
        elif mode == "feed":
            for field in (
                "comments",
                "{*}commentRss",
                "{http://purl.org/rss/1.0/modules/slash/}comments",
            ):
                assert n.findtext(field) == o.findtext(field)
        else:
            assert "<h3>실시간 인기기사</h3>" in contents[1]
            assert urls(contents[1].split("<h3>실시간 인기기사</h3>")[1], "a", "href") == urls(
                contents[0].split("<h3>실시간 인기기사</h3>")[1], "a", "href"
            )
            for name in ("type", "medium", "url"):
                assert unquote(o.find("{*}content").get(name)) == unquote(n.find("{*}content").get(name))
    print(mode, len(targets), "ordered categories, summary, comment references, images and links OK")


def compare_feed(name, reference, body, headers, *, full=True):
    mode = "feed" if name == "car" else name
    expected = extract(reference, mode)
    assert headers["content-type"].startswith(
        "application/atom+xml" if name == "atom" else "application/rss+xml"
    )
    doc = XML.fromstring(body)
    published = extract(doc, mode)
    if full and name != "mdfeed":
        verify_content(reference, doc, mode)
    assert len(published) == len(expected) == (0 if name == "mdfeed" else 50)
    assert len({guid for guid, *_ in published}) == len(published)
    for actual, saved in zip(published, expected, strict=True):
        for key, left, right in zip(
            ("GUID", "URL", "publication", "author", "title"), actual, saved, strict=True
        ):
            assert left == right, (name, key)
    assert not any(
        term in body
        for term in [b"<script", b"[econ_ad", b"[with_ad", b"adsbygoogle", b"googletagmanager.com"]
    )
    print(name, len(published), "saved GUIDs, order, URLs, titles, dates and bylines OK")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--combined", action="store_true")
    cli.add_argument("--port", type=int, choices=[4280, 4281], default=4281)
    options(cli)
    cli.add_argument("--feeds", help="UTC capture of the five feed files for --increment")
    args = cli.parse_args()
    folder = feed_folder(args.increment, args.feeds)
    if folder:
        if not args.combined:
            cli.error("--increment requires --combined")
        capture(args.increment)

    def get(path, **opts):
        return request(path, port=args.port, **opts)

    def reference_file(name):
        if folder:
            return local(folder / (name + ".xml"))
        if args.combined:
            return (
                BASE
                / ".local/dev/archive/public"
                / ("rss--feed-.xml" if name == "feed" else f"feed-feed-{name}-.xml")
            )
        return BASE / ".local/http" / (name + ".body")

    assert get("/feed", status=301)[1]["location"] == "/feed/"
    for name, path in [
        ("feed", "/feed/"),
        ("atom", "/feed/atom/"),
        ("csfeed", "/feed/csfeed/"),
        ("mdfeed", "/feed/mdfeed/"),
    ]:
        compare_feed(name, XML.parse(reference_file(name)).getroot(), *get(path), full=args.combined)
    for path in ("/category/car/feed/", "/category/economy/feed/", "/category/car/feed/atom/"):
        body, headers = get(path)
        result = XML.fromstring(body)
        posts = extract(result, "atom" if "atom" in path else "feed")
        assert len(posts) == 50
        if args.combined and path == "/category/car/feed/":
            reference = (
                reference_file("car")
                if folder
                else BASE / ".local/dev/archive/public/rss--category-car-feed-.xml"
            )
            compare_feed("car", XML.parse(reference).getroot(), body, headers)
    print("Category feed counts OK")


if __name__ == "__main__":
    main()
