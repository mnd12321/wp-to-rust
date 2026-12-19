"""Check rendering through the private process only. Never execute hosted tags."""

import json
import os
from pathlib import Path
import subprocess
import sys
from http_check import check
from reader_check import Markup

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from target import Target, TransferError
from ingest import apply


def sample():
    publisher = "pub-" + "0" * 16
    return dict(
        container="GTM-" + "Z" * 8,
        analytics="G-" + "Y" * 10,
        client="ca-" + publisher,
        slot="1" * 10,
        publisher="demo-site",
        push="1" * 7,
        google=[c * 43 for c in "abc"],
        naver="f" * 40,
        ads="google.com, " + publisher + ", DIRECT\n",
    )


def render(target, missing=False):
    p = subprocess.run(
        target.command(["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--release-proof"]),
        cwd=BASE,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=45,
    )
    if missing:
        assert p.returncode == 2 and not p.stdout
        return
    if p.returncode != 0:
        raise SystemExit("Offline release rendering failed")
    return json.loads(p.stdout)


def verify(target, settings, port=4281):
    from media_http import get

    bundle = render(target)
    assert "Disallow: /\n" not in bundle["robots"].split("User-agent: OctenSearchBot")[0]
    assert "Sitemap: https://econmingle.com/news-sitemap.xml" in bundle["robots"]
    for path in ("/desk", "/api/", "/preview/", "/wp-admin/"):
        assert "Disallow: " + path in bundle["robots"]
    assert bundle["ads"] == settings["ads"]
    worker = bundle.get("pushWorker")
    assert worker == {
        "path": "/sw.js",
        "body": 'importScripts("https://cdn.taboola.com/webpush/tsw.js");',
        "headers": {
            "Content-Type": "application/javascript; charset=utf-8",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
            "Content-Security-Policy": "script-src 'self' https://cdn.taboola.com",
        },
    }
    for script in ("/sw.js", "/firebase-messaging-sw.js"):
        denied, _ = get(script, 404, port=port)
        assert b"importScripts" not in denied and b"firebase" not in denied
    assert "firebase-messaging-sw" not in str(bundle)
    for path in ("/ads.txt", "/ads"):
        body, h = get(path, port=port)
        assert body == settings["ads"].encode() and h["content-type"].startswith("text/plain")
    assert "Disallow: /\n" in get("/robots.txt", port=port)[0].decode()
    for name in ("home", "article", "amp", "author", "category", "search", "tag"):
        html = bundle[name]
        page = Markup(html)
        assert 'href="/desk' not in html and 'class="private"' not in html
        assert "127.0.0.1" not in html and "localhost" not in html
        robots = page.one("meta", name="robots")["content"]
        if name in ("category", "search", "tag"):
            assert robots == "follow, noindex"
        else:
            assert "noindex" not in robots and "index" in robots
            assert "max-image-preview:large" in robots or name == "home"
            assert page.one("link", rel="canonical")["href"].startswith("https://econmingle.com/")
        assert [m["content"] for m in page.all("meta", name="google-site-verification")] == settings[
            "google"
        ]
        assert page.one("meta", name="naver-site-verification")["content"] == settings["naver"]
        if name == "amp":
            ad = page.one("amp-ad", type="adsense")
            embed = page.one("amp-embed", type="taboola")
            assert embed["data-publisher"] == settings["publisher"]
            assert not page.all("amp-analytics") and settings["container"] not in html
        else:
            if name == "article":
                page.one("button", id="ssb-share-btn")
                page.one("section", id="comments")
                if page.stories():
                    page.one("aside", **{"data-related": "true"})
            assert html.count(settings["container"]) == 2
            assert html.count(settings["analytics"]) == 2 + int(name=="article")
            assert html.count("'send_to':'"+settings["analytics"]+"'") == int(name=="article")
            assert html.count("gtag('config'") == 1 and "page_view" not in html
            assert html.count("gtag('event','view_post'") == int(name == "article")
            assert html.count("cdn.taboola.com/libtrc/" + settings["publisher"] + "/loader.js") == 1
            assert (
                html.count(
                    "cdn.taboola.com/webpush/publishers/" + settings["push"] + "/taboola-push-sdk.js"
                )
                == 1
            )
            assert html.count('id="taboola-below-article-thumbnails"') == int(name == "article")
            assert html.count("adsbygoogle.js?client=" + settings["client"]) == 1
            assert html.count('class="adsbygoogle"') == int(name == "article")
            if name != "article":
                continue
            ad = page.one("ins", **{"class": "adsbygoogle"})
        assert ad["data-ad-client"] == settings["client"] and ad["data-ad-slot"] == settings["slot"]
    path = bundle["path"]
    for url in ("/", path, path + "?amp=1", path + "?release=1"):
        body, headers = get(url, port=port)
        assert "script-src 'self'" in headers["content-security-policy"]
        assert b"noindex,nofollow" in body
        assert all(
            k.encode() not in body
            for k in (
                settings["container"],
                settings["client"],
                settings["analytics"],
                "taboola.com",
                "googletagmanager.com",
            )
        )
    print("Release rendering, GA/GTM, AdSense, Taboola, AMP, crawler rules and private isolation OK")
    return bundle


def synthetic():
    target = Target("disposable")
    config = sample()
    check("GET", "/ads.txt", status=404)
    render(target, missing=True)
    for bad in (
        dict(config, publisher='x" invalid'),
        dict(config, google=["?"] * 3),
        dict(config, ads="<script>"),
        dict(config, extra="extra"),
    ):
        try:
            apply(target, "channels.sql", [bad])
        except TransferError:
            continue
        raise AssertionError("Invalid configuration accepted")
    assert apply(target, "channels.sql", [config]) == 1
    assert apply(target, "channels.sql", [config]) == 0
    try:
        apply(target, "channels.sql", [dict(config, slot="2" * 10)])
    except TransferError:
        pass
    else:
        raise AssertionError("Conflicting profile accepted")
    bundle = verify(target, config)
    if os.getenv("ECON_TEST_BROWSER") == "1":
        subprocess.run(
            ["node", "tests/browser/channels.mjs"],
            cwd=BASE,
            input=json.dumps(bundle, ensure_ascii=False).encode(),
            timeout=90,
            check=True,
        )


if __name__ == "__main__":
    synthetic()
