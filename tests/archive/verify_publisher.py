"""Verify the privately deployed logo and attribution against saved public sources."""

import hashlib
import json
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from catalog import encode_route
from channel_check import render
from channels import AMP, ARTICLES, LISTS, SAVED
from media_http import get, media_response
from publication import ARCHIVE
from publisher import identity
from publisher_check import DESKTOP, MOBILE, verify_page
from reader_http_check import media_requests, validate_media
from reader_http_check import render as http_render
from target import Target


class Navigation(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.links = []
        self.pictures = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs).get("href", ""))
        if tag in {"img", "amp-img"}:
            self.pictures.append(dict(attrs))


def verify_navigation(data, payload):
    profiles = [u for u in data["links"] if urlsplit(u).hostname in {"twitter.com", "www.facebook.com"}]
    assert len(profiles) == 2
    before = "https://www.google.com/preferences/source?q=econmingle.com"
    after = "https://www.google.com/preferences/favorites?q=econmingle.com"
    sections = set()
    for name in (*ARTICLES, *LISTS, AMP):
        links = Navigation((SAVED / name).read_text()).links
        target = int(name in ARTICLES or name == AMP)
        assert links.count(before) == target and all(links.count(u) == 1 for u in profiles)
        sections.update(
            urlsplit(u).path
            for u in links
            if u.startswith("https://econmingle.com/category/") and urlsplit(u).path.count("/") == 3
        )
    assert len(sections) == 13
    for name in ("home", "ampHome", "article", "amp", "author", "ampAuthor"):
        links = Navigation(payload[name]).links
        assert links.count(after) == int(name in {"article", "amp"}) and before not in links
        assert all(links.count(u) == 1 for u in profiles) and sections <= set(links)
    print("16 saved sources, 13 category links, two publisher accounts and Google favorites link OK")


def wordmarks(t, data):
    historical = list((ARCHIVE / "public").glob("author-*.html"))
    assert len(historical) == 11
    for f in historical:
        saved = Navigation(f.read_text()).pictures
        old = [p for p in saved if "photo-shadow" in p.get("class", "").split()]
        assert len(old) == 1
        assert unquote(urlsplit(old[0]["src"]).path) == data["logo"] and old[0].get("alt", "") == ""
    paths = (
        [SAVED / name for name in (*ARTICLES, *LISTS, AMP)]
        + historical
        + list((ARCHIVE / "public").glob("page-*.html"))
    )
    assert len(paths) == 33
    for f in paths:
        photos = Navigation(f.read_text()).pictures
        originals = {
            unquote(urlsplit(p["src"]).path)
            for p in photos
            if p.get("alt") == "이콘밍글" and p.get("src")
        }
        assert {DESKTOP, MOBILE} <= originals
    for path, width in ((DESKTOP, 268), (MOBILE, 300)):
        _, wire = encode_route(path.removeprefix("/wp-content/uploads/"))
        body, headers = get(wire, port=4280)
        import struct

        assert body.startswith(b"\x89PNG\r\n\x1a\n") and struct.unpack(">II", body[16:24]) == (width, 60)
        digest = hashlib.sha256(body).hexdigest()
        assert headers["etag"] == '"' + digest + '"' and headers["content-type"] == "image/png"
        assert media_response(wire, 4280) == headers["etag"]
        response = http_render(t, media_requests(wire, headers["etag"]))
        assert (
            validate_media(response, True, archived=True) == headers["etag"]
            and response[0]["sha256"] == digest
        )
    print("33 source pages, mobile and desktop PNGs, 11 shared publisher emblems OK")


def dimensions(body, side):
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            "mjpeg",
            "-i",
            "pipe:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
        ],
        input=body,
        capture_output=True,
        check=True,
        timeout=8,
    )
    [logo] = json.loads(probe.stdout)["streams"]
    assert (logo["width"], logo["height"]) == (side, side)


class Icons(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html.split("</head>", 1)[0])

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and a.get("rel") in {"icon", "apple-touch-icon"}:
            self.tags.append((a["rel"], a.get("sizes", ""), a["href"]))
        if tag == "meta" and a.get("name") == "msapplication-TileImage":
            self.tags.append((a["name"], "", a["content"]))


def read_icons(target, n):
    files = [SAVED / f for f in (*ARTICLES, *LISTS, AMP)]
    for kind in ("author", "page"):
        files.extend((ARCHIVE / "public").glob(kind + "-*.html"))
    assert len(files) == n
    expected = sorted(Icons(files[0].read_text()).tags)
    assert all(sorted(Icons(f.read_text()).tags) == expected for f in files)
    sides = {
        ("icon", "32x32"): 32,
        ("icon", "192x192"): 192,
        ("apple-touch-icon", ""): 180,
        ("msapplication-TileImage", ""): 270,
    }
    assert len(expected) == 4 and {(t, s) for t, s, _ in expected} == set(sides)
    for name, sizes, href in expected:
        side = sides[(name, sizes)]
        url = urlsplit(href)
        assert (
            url.scheme == "https"
            and url.netloc == "econmingle.com"
            and not url.query
            and not url.fragment
        )
        path = url.path
        assert path.startswith("/wp-content/uploads/") and path.endswith(f"-{side}x{side}.jpg")
        body, h = get(path, port=4280)
        digest = hashlib.sha256(body).hexdigest()
        etag = '"' + digest + '"'
        assert h["etag"] == etag and h["content-type"] == "image/jpeg"
        dimensions(body, side)
        results = http_render(target, media_requests(path, etag))
        assert validate_media(results, True, archived=True) == etag
        assert results[0]["sha256"] == digest and results[0]["headers"]["content-type"] == "image/jpeg"
        if side == 32:
            for item in http_render(
                target, [{"path": "/favicon.ico", "head": flag} for flag in (False, True)]
            ):
                assert item["status"] == 302 and item["headers"]["location"] == href
    print(
        n,
        "archived heads, four square icons, original bytes, validators, ranges and favicon redirect OK",
    )
    return expected


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    t = Target("vultr")
    data, n = identity()
    assert json.loads(t.sql("SELECT profile FROM publisher_identity WHERE singleton")) == data
    key, wire = encode_route(data["logo"].removeprefix("/wp-content/uploads/"))
    assert key.hex() == data["key"]
    digest = t.sql(
        "SELECT sha256 FROM wp_image_routes JOIN media_objects USING(object_key) JOIN publisher_identity ON path_hash=logo_key WHERE singleton"
    ).strip()
    body, h = get(wire, port=4280)
    assert (
        hashlib.sha256(body).hexdigest() == digest and media_response(wire, 4280) == '"' + digest + '"'
    )
    assert h["content-type"] == "image/jpeg" and body.startswith(b"\xff\xd8")
    dimensions(body, 512)
    expected = read_icons(t, n)
    wordmarks(t, data)
    payload = render(t)
    verify_navigation(data, payload)
    for names, kind in [
        (("home", "ampHome"), "home"),
        (("article", "amp"), "story"),
        (("author", "ampAuthor"), "profile"),
    ]:
        for name in names:
            verify_page(payload[name], data, kind)
            assert sorted(Icons(payload[name]).tags) == expected
    assert len(payload["info"]) == 12
    for item in payload["info"].values():
        verify_page(item, data, "info")
        assert sorted(Icons(item).tags) == expected
    paths = t.sql("SELECT path FROM reader_authors ORDER BY path").splitlines()
    assert len(paths) == len(set(paths)) == 11 and all(x.startswith("/author/") for x in paths)
    for path in ["/", *paths]:
        for suffix in ("", "?amp=1"):
            doc, _ = get(quote(path, safe="/%-._~") + suffix, port=4280)
            verify_page(doc.decode(), data, "home" if path == "/" else "profile")
    print(n, "sources, publisher logo bytes, 512px dimensions, 18 release and 24 private documents OK")


if __name__ == "__main__":
    main()
