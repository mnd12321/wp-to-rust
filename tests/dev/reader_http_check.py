"""Probe the isolated public reader with HTTP requests without opening a socket.
No arbitrary destination, headers, personal information or write request.
"""

import json
import os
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


def browser_submission(target, path, article, contact):
    scripts = ["/static/contact.js", "/static/reader.js"]
    resources = dict(zip(scripts, render(target, [dict(path=p) for p in scripts]), strict=True))
    pages = {path: article, "/contact/": contact, **resources}
    assert all(row["status"] == 200 for row in pages.values())
    subprocess.run(
        ["node", "tests/browser/visitor.mjs"],
        cwd=BASE,
        input=json.dumps(dict(path=path, resources=pages)),
        text=True,
        check=True,
        timeout=60,
    )


def edge(row, archived=False):
    policy = row["headers"].get("cloudflare-cdn-cache-control")
    cacheable = archived and row["status"] in {200, 304}
    assert policy == ("max-age=3600, must-revalidate" if cacheable else "no-store"), (
        "edge",
        row["status"],
        policy,
    )


def verify(target, path, asset, draft=None, *, archived=False):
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
    amp_encoded = expect(path + "?amp=0&%61mp=%31")
    regular_encoded = expect(path + "?amp=1&%61mp=0")
    icon = expect("/favicon.ico", 302)
    icon_head = expect("/favicon.ico", 302, head=True)
    robots = expect("/robots.txt")
    sellers = expect("/ads.txt")
    alias = expect("/ads")
    worker = expect("/sw.js")
    contact = expect("/contact/")
    photo = expect(asset)
    expect(asset + "?v=1")
    expect(asset, 206, first_bytes=True)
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
        edge(row, i == photo and archived)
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

    for n in (home, article, again, head, regular_encoded, contact, missing, gone):
        h = responses[n]["headers"]
        policy = h["content-security-policy"]
        assert "frame-ancestors 'self'" in policy and h["x-frame-options"] == "SAMEORIGIN"
        assert "frame-src" not in policy and "object-src 'none'" in policy
    for n in (amp, amp_encoded):
        h = responses[n]["headers"]
        assert "<html amp" in text(n)
        assert "x-frame-options" not in h and "frame-ancestors" not in h["content-security-policy"]
    assert "<html amp" not in text(regular_encoded)
    assert responses[article]["sha256"] == responses[again]["sha256"]
    assert not text(head) and responses[head]["size"] == 0
    assert "googletagmanager.com" in text(home) and "max-image-preview:large" in text(article)
    assert text(article).count("gtag('event','view_post'") == 1
    assert 'id="taboola-below-article-thumbnails"' in text(article)
    assert "adsbygoogle.js" in text(article)
    assert 'rel="amphtml"' in text(article)
    assert "<html amp" in text(amp) and 'rel="canonical"' in text(amp)
    assert "noindex" not in text(article).split("</head>", 1)[0]
    icon_base = "https://econmingle.com/wp-content/uploads/2024/08/cropped-cropped-econmingle-"
    for n in (icon, icon_head):
        assert responses[n]["headers"]["location"] == icon_base + "32x32.jpg"
    for n in (home, article, amp, contact):
        assert text(n).count('<link rel="icon"') == 2 and '<link rel="icon" href="data:' not in text(n)
        for side in (32, 192):
            size = f"{side}x{side}"
            assert f'<link rel="icon" href="{icon_base}{size}.jpg" sizes="{size}">' in text(n)
        assert f'<link rel="apple-touch-icon" href="{icon_base}180x180.jpg">' in text(n)
        assert f'<meta name="msapplication-TileImage" content="{icon_base}270x270.jpg">' in text(n)
    assert "Disallow: /desk" in text(robots) and "Allow: /" in text(robots)
    assert text(alias) == text(sellers) and "google.com," in text(alias)
    assert responses[worker]["headers"]["service-worker-allowed"] == "/"
    assert "cdn.taboola.com" in text(worker)
    assert 'id="contact-form"' in text(contact) and 'action="/api/reader/contact"' in text(contact)
    assert "example.test" not in text(contact) and "예시 접수" not in text(contact)
    if draft and os.getenv("ECON_TEST_BROWSER") == "1":
        browser_submission(target, path, responses[article], responses[contact])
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
    for i, r in zip(links + [photo], render(target, repeat), strict=True):
        edge(r, i == photo and archived)
        assert r["status"] == 304 and not r["size"]
    print(
        "Offline public HTTP",
        len(inputs) + len(repeat),
        "requests, robots, ads, analytics, worker, contact, assets, RSS/XML and private route isolation OK",
    )


def media_requests(path, etag="*"):
    return [
        dict(path=path),
        dict(path=path, head=True),
        dict(path=path, validator=etag),
        dict(path=path, first_bytes=True),
        dict(path=path, accept_webp=True),
    ]


def public_media(target, path, visible, etag="*"):
    return validate_media(render(target, media_requests(path, etag)), visible)


def validate_media(rows, visible, *, archived=False):
    for row in rows:
        edge(row, archived and visible)
    statuses = [r["status"] for r in rows]
    if not visible:
        assert statuses == [404] * 5
        for r in rows:
            h = r["headers"]
            assert "no-store" in h["cache-control"] and "noindex" in h["x-robots-tag"]
            assert "etag" not in h and "content-range" not in h and "location" not in h
        return
    assert statuses == [200, 200, 304, 206, 200], statuses
    full, head, match, partial, webp = rows
    headers = full["headers"]
    assert full["size"] == int(headers["content-length"]) > 4
    assert head["size"] == match["size"] == 0
    assert partial["size"] == 4 and partial["headers"]["content-range"] == f"bytes 0-3/{full['size']}"
    assert webp["sha256"] == full["sha256"]
    for r in rows:
        h = r["headers"]
        assert h["etag"] == headers["etag"] and "noindex" not in h.get("x-robots-tag", "")
        assert "must-revalidate" in h["cache-control"] and "max-age=0" in h["cache-control"]
        if r["status"] != 304:
            assert h["content-type"] == headers["content-type"]
    return headers["etag"]


def shared_access(target, photo):
    import datetime as dt

    from http_check import check, req

    assert target.name == "disposable"

    def post(doc, action, item=None, when=""):
        return check("POST", "/api/articles", req(doc, action, item, when))

    paths = [photo["url"], photo["thumb"]]
    first = dict(
        title="표지 확인",
        slug="cover-check",
        category="car",
        author="편집팀",
        featured=photo["id"],
        blocks=[dict(kind="paragraph", html="첫 사진")],
    )
    second = dict(first, title="재사용 확인", slug="repeated-picture")
    later = (dt.datetime.now(dt.timezone(dt.timedelta(hours=9))) + dt.timedelta(days=2)).strftime(
        "%Y-%m-%dT%H:%M"
    )
    pending = post(first, "schedule", when=later)
    for p in paths:
        assert check("GET", p)
        public_media(target, p, False)
    canceled = post(first, "cancel", pending)
    live1 = post(first, "publish", canceled)
    tags = [public_media(target, p, True) for p in paths]
    live2 = post(second, "publish")
    post(first, "unpublish", live1)
    for p, tag in zip(paths, tags, strict=True):
        assert public_media(target, p, True, tag) == tag
    post(second, "unpublish", live2)
    for p, tag in zip(paths, tags, strict=True):
        public_media(target, p, False, tag)
    print("Shared originals and thumbnails, scheduled, public and withdrawn GET, HEAD, 304 and Range OK")


def imported_visibility(target):
    """Rebuild thumbnail links for pilot imports without exposing a later edit."""
    assert target.name == "disposable"
    migration = (BASE / "site/migrations/017_staff.sql").read_text().strip()
    assert migration.startswith("BEGIN;") and migration.endswith("COMMIT;")
    replay = migration.removeprefix("BEGIN;").removesuffix("COMMIT;")
    assert "COMMIT;" not in replay
    setup = """
    BEGIN;
    INSERT INTO media(id,filename,digest,path,thumb,mime,width,height)
      SELECT n,'sample.png',repeat('a',56)||n, '/wp-content/uploads/test/'||n||'.png',
        '/wp-content/uploads/preview/'||n||'-480.webp','image/png',600,420
        FROM generate_series(91000001,91000004) n;
    INSERT INTO articles(id,live_path,published_at) VALUES
      (92000001,'/car/first-test/',now()-interval '1 hour'),
      (92000002,'/car/next-test/',now()+interval '1 hour');
    INSERT INTO versions(article_id,rev,doc,action) VALUES
      (92000001,1,'{"title":"현재","featured":91000001,"blocks":[{"kind":"image","asset":91000002}]}','import'),
      (92000001,2,'{"title":"수정본","featured":91000003,"blocks":[]}','save'),
      (92000002,1,'{"title":"나중","featured":91000004,"blocks":[]}','import');
    INSERT INTO wp_imports(article_id,guid,source_digest)
      SELECT id,'fixture-'||id,repeat('d',64) FROM articles WHERE id IN (92000001,92000002);
    UPDATE articles SET live=1,head=CASE id WHEN 92000001 THEN 2 ELSE 1 END
      WHERE id IN (92000001,92000002);
    DELETE FROM live_assets WHERE article_id IN (92000001,92000002);
    """
    probe = """
    SELECT array_agg(media_id ORDER BY media_id) FROM public_assets
      WHERE article_id IN (92000001,92000002);
    UPDATE articles SET published_at=now() WHERE id=92000002;
    SELECT array_agg(media_id ORDER BY media_id) FROM public_assets WHERE article_id=92000002;
    UPDATE articles SET live=NULL WHERE id=92000001;
    SELECT count(*) FROM public_assets WHERE article_id=92000001;
    ROLLBACK;
    """
    state = target.sql(setup + replay * 2 + probe)
    assert state.splitlines() == ["{91000001,91000002}", "{91000004}", "0"], state
    print("Rebuilt imported thumbnail access twice, excluding drafts, future and withdrawn stories OK")


def run():
    from http_check import check, png, upload

    target = Target("disposable")
    path, asset = target.sql(
        "SELECT p.path,m.path FROM published p JOIN media m ON m.id=(p.doc->>'featured')::bigint WHERE m.wp_source AND EXISTS(SELECT FROM wp_image_routes r WHERE r.path=m.path) ORDER BY p.id LIMIT 1"
    ).split("|")
    hidden = upload(png(204), name="unpublished-probe.png")
    verify(target, path, asset, hidden["url"], archived=True)
    imported_visibility(target)
    shared_access(target, hidden)
    assert b"Disallow: /\n" in check("GET", "/robots.txt")
    assert b"googletagmanager.com" not in check("GET", path).split(b"</head>", 1)[0]
    check("GET", "/sw.js", status=404)


if __name__ == "__main__":
    assert __debug__
    run()
