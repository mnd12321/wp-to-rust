"""Cross-check the private site and public reader in memory. No HTTP beyond the tunnel."""

import hashlib
import json
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tests/dev"), str(BASE / "tools/transfer")]
from media_http import get
from reader_http_check import edge, media_requests, render, validate_media
from target import Target
from verify_index import NS, ORIGIN, SAVED, links, news_names

INDEX = "/sitemap_index.xml"
NEWS = "/news-sitemap.xml"
MORE = [
    "/locations.kml",
    "/main-sitemap.xsl",
    "/video-sitemap.xsl",
    "/news-sitemap.xsl",
    "/main-sitemap.css",
    "/video-sitemap.css",
    "/news-sitemap.css",
    "/feed/",
    "/feed/atom/",
    "/feed/csfeed/",
    "/feed/mdfeed/",
    "/feed/rss2/",
    "/comments/feed/",
    "/comments/feed/atom/",
]


# The importer adds 480px public fallbacks below uploads/preview. Exempt
# exactly those image URLs, never the editor's /preview/<id>/ routes.
THUMB = re.compile(
    re.escape(ORIGIN) + r"""(/wp-content/uploads/preview/[0-9a-f]{64}-480\.webp)(?=["'<\s&])"""
)


def published_thumbnails(target):
    # A successful GET on the editor tunnel can mask a missing publication
    # link. Derive the live set independently of the access table.
    lines = target.sql(
        """
        BEGIN READ ONLY;
        WITH expected AS MATERIALIZED (
          SELECT a.id AS article_id,m.id AS media_id
          FROM articles a JOIN versions p ON (p.article_id,p.rev)=(a.id,a.live)
          CROSS JOIN LATERAL (
            SELECT p.doc->>'featured' AS id
            UNION SELECT b->>'asset' FROM jsonb_array_elements(p.doc->'blocks') b
          ) photo
          JOIN media m ON m.id=photo.id::bigint AND NOT m.wp_source
          WHERE NOT a.in_trash AND a.published_at<=statement_timestamp()
        ), diff AS (
          (SELECT * FROM expected EXCEPT SELECT article_id,media_id FROM public_assets)
          UNION ALL
          (SELECT article_id,media_id FROM public_assets EXCEPT SELECT * FROM expected)
        )
        SELECT (SELECT count(*) FROM diff), coalesce(json_agg(DISTINCT m.thumb),'[]')
          FROM expected e JOIN media m ON m.id=e.media_id;
        ROLLBACK;
        """
    )
    diff, raw = lines.split("|", 1)
    assert diff == "0", ("wrong live photo memberships", diff)
    paths = set(json.loads(raw))
    assert all(
        re.fullmatch(r"/wp-content/uploads/(?:preview|20\d\d/\d\d)/[0-9a-f]{64}-480\.webp", p)
        for p in paths
    )
    return paths


def check_attachments(target, paths):
    for start in range(0, len(paths), 16):
        group = paths[start : start + 16]
        n = len(media_requests(group[0]))
        rows = render(target, [probe for p in group for probe in media_requests(p)])
        for i, path in enumerate(group):
            batch = rows[i * n : (i + 1) * n]
            validate_media(batch, True)
            row = batch[0]
            data, headers = get(path, port=4280)
            assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
            assert row["status"] == 200 and row["size"] == len(data)
            assert row["headers"]["content-type"] == headers["content-type"] == "image/webp"
            assert row["sha256"] == hashlib.sha256(data).hexdigest()


def same_xml(target, paths, thumbs):
    # Use a bounded batch. The renderer itself has neither network listener nor editor routes.
    bodies = render(target, [dict(path=p) for p in paths])
    validate = []
    for p, entry in zip(paths, bodies, strict=True):
        text = entry["text"]
        private, h = get(p, port=4280)
        sha = hashlib.sha256(private).hexdigest()
        edge(entry)
        tags = entry["headers"]
        assert entry["status"] == 200 and entry["size"] == len(private) and sha == entry["sha256"], (
            "payload",
            p,
        )
        assert sha == hashlib.sha256(text.encode()).hexdigest()
        assert h["content-type"] == tags["content-type"] and tags["etag"] == h["etag"]
        assert "set-cookie" not in tags and "no-store" not in tags.get("cache-control", "")
        assert ("noindex" in tags.get("x-robots-tag", "")) == (p == INDEX)
        thumbs.update(THUMB.findall(text))
        visible = THUMB.sub("", text)
        assert not any(
            block in visible for block in ("127.0.0.1", ":4280/", "/desk/", "/preview/", "개발 환경")
        ), ("internal reference", p)
        if p.endswith(".css"):
            assert tags["content-type"] == "text/css; charset=utf-8" and "@namespace s " in text
        else:
            assert ET.fromstring(text).tag
        validate.extend([dict(path=p, head=True), dict(path=p, validator=tags["etag"])])
    checks = render(target, validate)
    for n, entry in enumerate(checks):
        edge(entry)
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
    thumbs = set()
    (index,) = same_xml(target, [INDEX], thumbs)
    paths = links(ET.fromstring(index["text"]))
    news = news_names(paths)
    assert set(paths) - set(news[1:]) == set(links(ET.parse(SAVED / "sitemap_index.xml").getroot()))
    targets = paths + MORE
    count = 0
    for offset in range(0, len(targets), 8):
        rows = same_xml(target, targets[offset : offset + 8], thumbs)
        for path, row in zip(targets[offset : offset + 8], rows, strict=True):
            if path in news:
                size = len(ET.fromstring(row["text"]).findall(NS + "url"))
                assert size <= 1000 and (path == NEWS or size > 0)
                assert path == news[-1] or size == 1000
                count += size
    generated = published_thumbnails(target)
    assert thumbs <= generated
    check_attachments(target, sorted(generated))
    missing = render(
        target,
        [
            dict(path=p)
            for p in [
                "/preview/1/",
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
        "KML, CSS, XSL and feed files,",
        len(thumbs),
        "linked thumbnails,",
        len(generated),
        "live generated thumbnails. Robots and missing pages OK",
    )


if __name__ == "__main__":
    main()
