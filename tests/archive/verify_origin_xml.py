"""Cross-check the private site and public reader in memory. No HTTP beyond the tunnel."""

import hashlib
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tests/dev"), str(BASE / "tools/transfer")]
from media_http import get
from reader_http_check import render
from target import Target
from verify_index import NS, ORIGIN, SAVED, links

INDEX = "/sitemap_index.xml"
NEWS = "/news-sitemap.xml"
MORE = [
    "/locations.kml",
    "/main-sitemap.xsl",
    "/video-sitemap.xsl",
    "/news-sitemap.xsl",
    "/feed/",
    "/feed/atom/",
    "/feed/csfeed/",
    "/comments/feed/",
    "/comments/feed/atom/",
]


def same_xml(target, paths):
    # Use a bounded batch. The renderer itself has neither network listener nor editor routes.
    bodies = render(target, [dict(path=p) for p in paths])
    validate = []
    for p, entry in zip(paths, bodies, strict=True):
        text = entry["text"]
        private, h = get(p, port=4280)
        sha = hashlib.sha256(private).hexdigest()
        tags = entry["headers"]
        assert entry["status"] == 200 and entry["size"] == len(private) and sha == entry["sha256"], (
            "payload",
            p,
        )
        assert sha == hashlib.sha256(text.encode()).hexdigest()
        assert h["content-type"] == tags["content-type"] and tags["etag"] == h["etag"]
        assert "set-cookie" not in tags and "no-store" not in tags.get("cache-control", "")
        assert ("noindex" in tags.get("x-robots-tag", "")) == (p == INDEX)
        assert not any(
            block in text for block in ("127.0.0.1", ":4280/", "/desk/", "/preview/", "개발 환경")
        )
        assert ET.fromstring(text).tag
        validate.extend([dict(path=p, head=True), dict(path=p, validator=tags["etag"])])
    checks = render(target, validate)
    for n, entry in enumerate(checks):
        p = paths[n // 2]
        assert entry["status"] == (304 if n % 2 else 200) and not entry["size"], ("validator", p)
        assert entry["headers"]["etag"] == bodies[n // 2]["headers"]["etag"]
    return bodies


def main():
    if not __debug__ or len(sys.argv) != 1:
        raise SystemExit("Run directly without options")
    target = Target("vultr")
    (start,) = render(target, [dict(path="/robots.txt")])
    assert start["status"] == 200
    robots = start["text"].splitlines()
    assert set(line.split()[1] for line in robots if line.startswith("Sitemap: ")) == {
        ORIGIN + INDEX,
        ORIGIN + NEWS,
    }
    assert (
        "User-agent: *\nAllow: /\n" in start["text"]
        and "User-agent: OctenSearchBot\nDisallow: /" in start["text"]
    )
    (index,) = same_xml(target, [INDEX])
    paths = links(ET.fromstring(index["text"]))
    assert set(paths) == set(links(ET.parse(SAVED / "sitemap_index.xml").getroot()))
    targets = paths + MORE
    for offset in range(0, len(targets), 8):
        rows = same_xml(target, targets[offset : offset + 8])
        for path, row in zip(targets[offset : offset + 8], rows, strict=True):
            if path == NEWS:
                count = len(ET.fromstring(row["text"]).findall(NS + "url"))
                assert count <= 1000
    missing = render(
        target,
        [
            dict(path=p)
            for p in [
                "/post-sitemap0.xml",
                "/post-sitemap01.xml",
                "/news-sitemap1.xml",
                "/news-sitemap01.xml",
            ]
        ],
    )
    assert all(r["status"] == 404 and "no-store" in r["headers"]["cache-control"] for r in missing)
    print(
        "Public and private XML identical, GET, HEAD and 304 confirmed:",
        len(paths),
        "sitemaps,",
        count,
        "recent news items,",
        len(MORE),
        "KML, XSL and feed files. Robots and missing pages OK",
    )


if __name__ == "__main__":
    main()
