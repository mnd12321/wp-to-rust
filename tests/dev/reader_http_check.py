"""Probe the isolated public reader with HTTP requests without opening a socket.
No arbitrary destination, headers, personal information or write request.
"""

import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from target import Target


def render(target, inputs):
    command = target.command(
        ["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--reader-proof"]
    )
    data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in inputs)
    p = subprocess.run(command, cwd=BASE, input=data, text=True, capture_output=True, timeout=100)
    if p.returncode:
        raise RuntimeError("Offline HTTP read failed")
    rows = [json.loads(line) for line in p.stdout.splitlines()]
    assert len(rows) == len(inputs)
    return rows


def verify(target, path, asset, draft=None):
    inputs = []
    codes = []

    def expect(p, code=200, **opts):
        inputs.append(dict(path=p, **opts))
        codes.append(code)
        return len(inputs) - 1

    home = expect("/")
    article = expect(path)
    again = expect(path)
    head = expect(path, head=True)
    amp = expect(path + "?amp=1")
    robots = expect("/robots.txt")
    sellers = expect("/ads.txt")
    alias = expect("/ads")
    worker = expect("/sw.js")
    contact = expect("/contact/")
    photo = expect(asset)
    if draft:
        expect(draft, 404)
    hidden = expect("/preview/1/", 404)
    for p in [
        "/desk",
        "/desk/new",
        "/static/desk.js",
        "/api/session",
        "/api/articles",
        "/api/operations",
        "/api/reader/contact",
        "/wp-json/wp/v2/posts",
        "/wp-admin/",
        "/wp-login.php",
        "/firebase-messaging-sw.js",
    ]:
        expect(p, 404)
    missing = expect("/car/no-story-in-this-check-here/", 404)
    gone = expect("/entertainment/namjin-past-news/", 410)
    expect("/", 421, host="other.invalid")
    expect("/", 421, host="127.0.0.1:4280")
    expect("/", 421, host="econmingle.com.invalid")
    variant = expect(path + "?amp=1", 301, host="www.econmingle.com")
    root = expect("/", 301, host="www.econmingle.com")
    redirect = expect("/feed", 301)
    links = [
        expect(p)
        for p in (
            "/sitemap_index.xml",
            "/news-sitemap.xml",
            "/post-sitemap1.xml",
            "/feed/",
            "/feed/atom/",
            "/feed/csfeed/",
        )
    ]
    responses = render(target, inputs)
    for i, (row, expected) in enumerate(zip(responses, codes, strict=True)):
        assert row["status"] == expected, ("status", i, row["status"], expected)
        h = row["headers"]
        assert "set-cookie" not in h
        assert h.get("x-content-type-options") == "nosniff"
        if i == links[0]:
            assert h.get("x-robots-tag") == "noindex"
        elif expected in [200, 301]:
            assert "noindex" not in h.get("x-robots-tag", "")
        if expected >= 400:
            assert "no-store" in h["cache-control"]
            assert "noindex" in h.get("x-robots-tag", "")
            assert "location" not in h
        if row["text"]:
            assert "개발 환경" not in row["text"] and 'href="/desk' not in row["text"]

    def text(n):
        return responses[n]["text"]

    assert responses[article]["sha256"] == responses[again]["sha256"]
    assert not text(head) and responses[head]["size"] == 0
    assert "googletagmanager.com" in text(home) and "max-image-preview:large" in text(article)
    assert text(article).count("gtag('event','view_post'") == 1
    assert 'id="taboola-below-article-thumbnails"' in text(article)
    assert "adsbygoogle.js" in text(article)
    assert 'rel="amphtml"' in text(article)
    assert "<html amp" in text(amp) and 'rel="canonical"' in text(amp)
    assert "noindex" not in text(article).split("</head>", 1)[0]
    assert "Disallow: /desk" in text(robots) and "Allow: /" in text(robots)
    assert text(alias) == text(sellers) and "google.com," in text(alias)
    assert responses[worker]["headers"]["service-worker-allowed"] == "/"
    assert "cdn.taboola.com" in text(worker)
    assert 'id="contact-form"' in text(contact) and 'action="/api/reader/contact"' in text(contact)
    assert "example.test" not in text(contact) and "예시 접수" not in text(contact)
    assert responses[photo]["size"] > 0 and responses[photo]["headers"]["content-type"].startswith(
        "image/"
    )
    assert not text(hidden)
    assert "페이지를 찾을 수" in text(missing) and "삭제된 기사" in text(gone)
    assert responses[redirect]["headers"]["location"] == "/feed/"
    assert responses[root]["headers"]["location"] == "https://econmingle.com/"
    assert responses[variant]["headers"]["location"] == "https://econmingle.com" + path + "?amp=1"
    for n in links:
        XML.fromstring(text(n))
    repeat = [
        dict(path=inputs[n]["path"], validator=responses[n]["headers"]["etag"]) for n in links + [photo]
    ]
    for r in render(target, repeat):
        assert r["status"] == 304 and not r["size"]
    print(
        "Offline public HTTP",
        len(inputs) + len(repeat),
        "requests, robots, ads, analytics, worker, contact, assets, RSS/XML and private route isolation OK",
    )


def run():
    from http_check import check, png, upload

    target = Target("disposable")
    path, asset = target.sql(
        "SELECT p.path,m.path FROM published p JOIN media m ON m.id=(p.doc->>'featured')::bigint ORDER BY p.id LIMIT 1"
    ).split("|")
    hidden = upload(png(204), name="unpublished-probe.png")
    verify(target, path, asset, hidden["url"])
    assert b"Disallow: /\n" in check("GET", "/robots.txt")
    assert b"googletagmanager.com" not in check("GET", path).split(b"</head>", 1)[0]
    check("GET", "/sw.js", status=404)


if __name__ == "__main__":
    assert __debug__
    run()
