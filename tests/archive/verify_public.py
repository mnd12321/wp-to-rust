"""Compare every real HTTP document to its snapshot. Pipe only AMP to the local validator."""

import argparse
import gzip
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from http.client import HTTPConnection
from itertools import chain, islice
from pathlib import Path
from threading import local
from time import monotonic
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
import related
from additions import options, original_counts, supplement
from body_text import compare_body, expected_body, source_layouts
from compare_reference import check_original, expected_search, projected
from ingest import TYPES
from line_breaks import cases as break_cases
from parity import core
from publication import ARCHIVE, combined_directory, media_rows, posts
from search import ORIGIN, PRIOR, ROOT, Head, samples, verify
from target import Target

RETIRED = re.compile(
    r"ai-faq-generator/|ai-(?:faq|chatbot|quiz|summary)-box|\[aifaq_calculator|\[/?(?:rank_math_contact_info|fluentform)\b|summary-modal-panel",
    re.I,
)
FORBIDDEN = re.compile(
    r"<(?:script|iframe)[^>]+(?:googletagmanager|googlesyndication|taboola|youtube)|<amp-(?:analytics|ad |embed |youtube)",
    re.I,
)
IMAGE = re.compile(
    r'<figure>(?:<picture><source type="image/webp" srcset="[^"]+"(?: sizes="[^"]+")?>)?<(?:amp-)?img src="([^"]+)" width="(\d+)" height="(\d+)" alt="([^"]*)"'
)
BYLINE = re.compile(r'<a href="([^"]+)" rel="author">([^<]*)</a>')


def fetch(client, path):
    assert path.startswith("/") and not path.startswith("//")
    client.request("GET", path, headers={"Accept-Encoding": "gzip"})
    res = client.getresponse()
    data = res.read()
    assert res.status == 200 and res.getheader("content-type", "").startswith("text/html")
    assert "noindex" in res.getheader("x-robots-tag", "")
    assert "no-store" in res.getheader("cache-control", "")
    assert res.getheader("content-security-policy")
    if res.getheader("content-encoding") == "gzip":
        data = gzip.decompress(data)
    return data.decode()


HREF = re.compile(r"""<a\s[^>]*?\bhref=["']([^"']+)["']""", re.I)


def internal_links(html, path):
    for href in HREF.findall(html):
        url = urlsplit(urljoin(ORIGIN + path, unescape(href)))
        if url.hostname in ("econmingle.com", "www.econmingle.com"):
            assert url.scheme == "https" and url.netloc == "econmingle.com"
            yield (
                url.path
                + ("?" + url.query if url.query else "")
                + ("#" + url.fragment if url.fragment else "")
            )


def article_links(post):
    urls = []
    for block in post["doc"]["blocks"]:
        for url in internal_links(block.get("html", ""), post["path"]):
            if url.startswith("/wp-admin/"):
                # Toolbar links are markup mistakes, never replay or export their query.
                assert "action=clear-breeze-cache" in url
            elif block["kind"] == "legacy" and url.startswith("/wp-content/uploads/"):
                # Placeholder replaced by a typed image in the final document.
                continue
            else:
                urls.append(url)
    return urls


PICTURE = re.compile(
    r'<picture><source type="image/webp" srcset="([^"]+)"(?: sizes="([^"]+)")?>'
    r'<img src="([^"]+)" ([^>]+)></picture>'
)


def alternatives(body, amp, publisher):
    matches = PICTURE.findall(body)
    # Header art uses its own width switch. Only the inline and card pictures
    # may negotiate WebP and require matching size lists and fallback paths.
    marks = body.count('<picture class="wordmark">')
    assert marks == int(publisher and not amp)
    assert len(matches) == body.count("<picture>") == body.count("</picture>") - marks
    assert not (amp and matches)
    for choices, sizes, src, attrs in matches:
        assert src.startswith("/wp-content/uploads/")
        group = re.findall(r' srcset="([^"]+)" sizes="([^"]+)"', attrs)
        if not group:
            assert not sizes and "srcset=" not in attrs and choices == src + ".webp"
            continue
        [(sources, spec)] = group
        assert sizes == spec
        expected = []
        for item in sources.split(", "):
            path, w = item.rsplit(" ", 1)
            assert path.startswith("/wp-content/uploads/") and re.fullmatch(r"[1-9][0-9]*w", w)
            expected.append(path + ".webp " + w)
        assert choices == ", ".join(expected)
    return len(matches)


def inspect(post, amp, body, expected, *, release=False):
    post = projected(post, expected.get("reference", {}))
    if post["id"] in expected.get("bindings", {}):
        post = dict(post, videoSchema=expected["bindings"][post["id"]])
    alternatives(body, amp, "publisher" in expected)
    if "related" in expected:
        related.check(body, expected["related"][post["id"]])
    assert ("<html amp" in body) == amp
    assert not RETIRED.search(body)
    assert not re.search(r"/wp-admin/|_wpnonce=|clear-breeze-cache", body, re.I)
    if not release:
        assert not FORBIDDEN.search(body)
    assert body.count('rel="canonical"') == 1
    assert body.count(f'id="more-{post["id"]}"') == 1
    assert body.count('rel="amphtml"') == int(not amp)
    assert body.count('id="comments"') == 1
    copy = body.split(f'<div class="copy" id="more-{post["id"]}">', 1)[1].split("</article>", 1)[0]
    for delimiter in [
        '<p class="rights">',
        '<div class="tags">',
        '<section class="discussion"',
        '<div id="taboola-below-article-thumbnails">',
        "<amp-embed ",
    ]:
        copy = copy.partition(delimiter)[0]
    assert not re.search(r"<p>\s*\[(?:with_ad|econ_ad)\s+[^]]+\]\s*</p>", unescape(copy), re.I)
    if "layouts" in expected:
        assert copy.endswith("</div>")
        compare_body(post["bodyText"], copy.removesuffix("</div>"))
    if "links" not in post:
        post["links"] = article_links(post)
    assert list(internal_links(copy, post["path"])) == post["links"]
    doc = post["doc"]
    head = Head(body)
    result = verify(
        post,
        {"id": post["id"], "amp": amp},
        amp,
        expected["pages"],
        expected["prior"],
        parsed=head,
        release=release,
        videos=int(ORIGIN + post["path"] in expected["video"]),
    )
    article = head.values[0]
    keywords = doc.get("focus", "").strip()
    assert head.tags.get("keywords") == (keywords or None)
    assert article.get("keywords") == (
        (keywords or None) if post.get("videoSchema", {}).get("hasKeywords", True) else None
    )
    assert head.article_tags == doc["tags"]
    if "publisher" in expected:
        from publisher_check import verify_nodes

        verify_nodes(head.values, expected["publisher"], "story")
    assert type(article["commentCount"]) is int
    assert article["commentCount"] == expected["counts"][post["id"]]
    thread = body.split('id="comments"', 1)[1].split("</section>", 1)[0]
    visible = thread.count('<li id="comment-')
    assert bool(visible) == bool(article["commentCount"])
    assert visible == thread.count('itemtype="https://schema.org/Comment"')
    assert visible == thread.count('itemprop="author" itemscope itemtype="https://schema.org/Person"')
    assert visible == thread.count('itemprop="datePublished"') == thread.count('itemprop="text"')
    assert (
        article["@type"] == "NewsArticle"
        and 'itemtype="https://schema.org/DiscussionForumPosting"' not in body
    )
    author = doc["author"].strip()
    address = expected["authors"][author]
    assert article["author"]["@id"] == article["author"]["url"] == ORIGIN + address
    [(href, name)] = BYLINE.findall(body)
    assert href == address and unescape(name) == author
    assert body.count('class="profile-link" href="' + address + '"') == 1
    assert (
        body.count(
            'class="favorite" href="https://www.google.com/preferences/favorites?q=econmingle.com"'
        )
        == 1
    )
    assert body.count('<p class="rights">') == 1
    assert "news.google.com/swg/" not in body
    featured = article["image"]
    tags = head.tags
    check_original(post, tags, expected.get("heads", {}), expected.get("breaks"))
    if doc.get("featured"):
        path, width, height = expected["photos"][doc["featured"]]
        assert (featured["url"], featured["width"], featured["height"]) == (ORIGIN + path, width, height)
    else:
        # Both historical articles without an assigned cover were captured on WP.
        original = expected["pages"][ORIGIN + post["path"]]
        for field in ["og:image", "og:image:width", "og:image:height", "og:image:type"]:
            assert tags[field] == original[field]
    assert featured["url"] == featured["@id"]
    assert tags["og:image:secure_url"] == tags["og:image"]
    card = post.get("social") or featured
    assert tags["og:image:width"] == str(card["width"])
    assert tags["og:image:height"] == str(card["height"])
    if post.get("social"):
        assert tags["og:image:type"] == TYPES[card["wire"].rsplit(".", 1)[-1].lower()]
    else:
        assert tags["og:image:type"] == featured["encodingFormat"]
    assert article["mainEntityOfPage"]["primaryImageOfPage"]["@id"] == featured["url"]
    blocks = [b for b in doc["blocks"] if b["kind"] == "image"]
    images = IMAGE.findall(body)
    for block, (url, w, h, alt) in zip(blocks, images, strict=True):
        assert unescape(url) == block["variant"]
        assert [int(w), int(h)] == post["dimensions"][block["variant"]]
        assert unescape(alt) == block["alt"]
    approval = expected.get("approvals", {}).get(post["id"])
    return result, len(images), core(head, approval=approval)


def snapshot(without_video=False):
    expected = {
        "pages": dict(samples()),
        "prior": json.loads((PRIOR / "fallback-heads.json").read_text()),
        "authors": {p["byline"]: p["path"] for p in combined_directory() if p["kind"] == "author"},
        "counts": original_counts(),
        "video": set()
        if without_video
        else {item.findtext("{*}loc") for item in XML.parse(ROOT / "http/video-sitemap.xml").getroot()},
        "photos": {k: (m["path"], m["width"], m["height"]) for k, m in media_rows().items()},
    }
    assert len(expected["authors"]) == 11 and len(expected["counts"]) == 10389
    assert len(expected["video"]) == (0 if without_video else 3)
    if not without_video and (ARCHIVE / "facts-details.jsonl").is_file():
        from video_schema import records

        expected["bindings"] = {r["id"]: r for r in records()}
        assert {ORIGIN + r["path"] for r in expected["bindings"].values()} == expected["video"]
    return expected


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("port", type=int, choices=[4280, 4281])
    cli.add_argument(
        "--without-video",
        action="store_true",
        help="Only for the disposable rehearsal without media bytes",
    )
    cli.add_argument(
        "--evidence", action="store_true", help="Write only the local cross-profile digests"
    )
    options(cli)
    args = cli.parse_args()
    assert not args.increment or (args.port == 4280 and args.evidence)
    assert not args.evidence or args.port == 4280
    assert not args.without_video or args.port == 4281
    Target("disposable" if args.port == 4281 else "vultr")
    expected = snapshot(args.without_video)
    expected["reference"], expected["heads"] = expected_search(
        "vultr" if args.port == 4280 else "disposable", args.increment
    )
    assert not args.evidence or len(expected["heads"]) == 10389
    if args.port == 4280:
        sys.path.insert(0, str(BASE / "tests/dev"))
        from publisher import identity

        expected["publisher"] = identity()[0]
    expected["breaks"] = break_cases(expected["heads"])
    extra, evidence = supplement(args.increment, expected, "http", args.evidence)
    if evidence:
        expected["layouts"] = source_layouts()
        expected["related"] = related.recommendations(chain(posts(), extra))
    sessions = local()
    clients = []

    def setup():
        sessions.http = HTTPConnection("127.0.0.1", args.port, timeout=30)
        clients.append(sessions.http)

    def visit(post):
        ident = post["id"]
        checks = []
        try:
            if evidence:
                post["bodyText"] = expected_body(post, *expected["layouts"])
            optimized = 0
            for amp in (False, True):
                html = fetch(sessions.http, post["path"] + ("?amp=1" if amp else ""))
                checks.append(inspect(post, amp, html, expected))
                optimized += html.count("<picture>")
            assert checks[0] == checks[1]
            return (
                ident,
                checks[0][2],
                checks[0][1],
                optimized,
                len(post.get("bodyText", ())),
                json.dumps({"id": ident, "html": html}, ensure_ascii=False),
            )
        except Exception as exc:
            raise RuntimeError(f"HTTP comparison failed for post {ident}, AMP {amp}") from exc

    count = images = choices = blocks = 0
    start = monotonic()
    todo = chain(posts(), extra)
    try:
        with ThreadPoolExecutor(4 if args.port == 4281 else 3, initializer=setup) as pool:
            while batch := list(islice(todo, 100)):
                for ident, proof, n, optimized, size, line in pool.map(visit, batch):
                    blocks += size
                    if evidence:
                        evidence.add(ident, proof)
                    choices += optimized
                    count += 1
                    images += n
                    print(line)
                if count % 1000 == 0:
                    print(
                        "Matched",
                        count,
                        "pairs",
                        round(monotonic() - start),
                        "s",
                        file=sys.stderr,
                        flush=True,
                    )
    finally:
        for client in clients:
            client.close()
    assert count == 10389 + len(extra)
    if evidence:
        evidence.finish(count)
        print(blocks, "ordered text and caption blocks per HTTP format", file=sys.stderr)
    print(
        count * 2,
        "HTTP documents, metadata, bylines and",
        images,
        "inline images per format OK, verified picture elements including cards",
        choices,
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
