"""Compare the private VM's fully assembled release to the frozen archive.
Pipe directly into the local AMP validator. No public listener and no vendor calls.
"""

import argparse
import gzip
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))

from additions import options, supplement
from body_text import expected_body, source_layouts
from channels import extract
from compare_reference import expected_search
from line_breaks import cases as break_cases
from related import recommendations
from search import reading_time
from verify_public import BASE, Target, article_links, inspect, posts, snapshot

ATTRIBUTION = re.compile(
    r"""gtag\('event','view_post',\{'send_to':'(G-[0-9A-Z]{8,16})','author_name':(".*?")\}\);"""
)


def verify_tags(html, amp, byline, c):
    for needle in ('href="/desk', 'class="private"', "127.0.0.1", "localhost", "noindex,nofollow"):
        assert needle not in html
    assert html.count('name="robots"') == 1
    base = "https://econmingle.com/wp-content/uploads/2024/08/cropped-cropped-econmingle-"
    assert html.count('<link rel="icon"') == 2
    for size in ("32x32", "192x192"):
        assert html.count(f'<link rel="icon" href="{base}{size}.jpg" sizes="{size}">') == 1
    assert html.count(f'<link rel="apple-touch-icon" href="{base}180x180.jpg">') == 1
    assert html.count(f'<meta name="msapplication-TileImage" content="{base}270x270.jpg">') == 1
    for source in ("google", "naver"):
        keys = c[source] if source == "google" else [c[source]]
        assert (
            re.findall(r'<meta name="' + source + r'-site-verification" content="([^"]+)">', html)
            == keys
        )
    ad = f'data-ad-client="{c["client"]}" data-ad-slot="{c["slot"]}"'
    assert html.count(ad) == html.count("data-ad-client=") == html.count("data-ad-slot=") == 1
    assert html.count('id="comments"') == 1
    assert html.count('id="ssb-share-btn"') == int(not amp)
    assert html.count('<aside data-related="true" class="bottom-rel-content-wrap">') == 1
    if amp:
        assert html.count("<amp-ad ") == 1 and html.count("<amp-embed ") == 1
        assert html.count('type="adsense" ' + ad) == 1
        assert html.count('type="taboola" data-publisher="' + c["publisher"] + '"') == 1
        assert 'data-placement="Below Article Thumbnails AMP"' in html
        assert '</p><div class="amp-slot">' in html
        assert not any(
            s in html
            for s in [
                "<amp-analytics",
                c["analytics"],
                c["container"],
                "googletagmanager.com",
                "cdn.taboola.com/",
                "adsbygoogle.js",
            ]
        )
    else:
        assert html.count(c["container"]) == 2 and html.count(c["analytics"]) == 3
        assert not re.search(r"gtag\('event','page_view'", html)
        [(measurement, name)] = ATTRIBUTION.findall(html)
        assert measurement == c["analytics"]
        assert json.loads(name) == byline
        for needle in [
            "gtag('config'",
            "gtag('event','view_post'",
            "gtag('config','" + c["analytics"] + "')",
            "googletagmanager.com/gtag/js?id=" + c["analytics"],
            "googletagmanager.com/gtm.js?id=" + c["container"],
            "googletagmanager.com/ns.html?id=" + c["container"],
            "adsbygoogle.js?client=" + c["client"],
            '</p><div class="ad-slot"><ins class="adsbygoogle"',
            'id="taboola-below-article-thumbnails"',
            "cdn.taboola.com/libtrc/" + c["publisher"] + "/loader.js",
            "cdn.taboola.com/webpush/publishers/" + c["push"] + "/taboola-push-sdk.js",
            "placement:'Below Article Thumbnails'",
            "window._taboola.push({flush:true})",
        ]:
            assert html.count(needle) == 1


def main():
    if not __debug__ or not stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode):
        raise SystemExit("Run without -O, piped to the local AMP validator")
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--evidence", action="store_true", help="Write only the local cross-profile digests"
    )
    options(cli)
    args = cli.parse_args()
    assert not args.increment or args.evidence
    target = Target("vultr")
    settings = extract()
    assert json.loads(target.sql("SELECT profile FROM channel_config WHERE singleton")) == settings
    truth = snapshot()
    truth["reference"], truth["heads"] = expected_search("vultr", args.increment)
    assert not args.evidence or len(truth["heads"]) == 10389
    truth["breaks"] = break_cases(truth["heads"])
    sys.path.insert(0, str(BASE / "tests/dev"))
    from publisher import identity

    truth["publisher"] = identity()[0]
    frozen = {}
    if args.evidence:
        truth["layouts"] = source_layouts()

    def remember(p):
        assert p["id"] not in frozen
        p["links"] = article_links(p)
        if args.evidence:
            p["bodyText"] = expected_body(p, *truth["layouts"], release=True)
        # Capture the full-text estimate before compacting 10k articles to image blocks.
        p["readingTime"] = reading_time(p["doc"])
        p.pop("source", None)
        p["doc"]["blocks"] = [b for b in p["doc"]["blocks"] if b["kind"] == "image"]
        frozen[p["id"]] = p

    for p in posts():
        remember(p)
    assert len(frozen) == 10389
    assert sum(len(p["links"]) for p in frozen.values()) == 6435
    extra, evidence = supplement(args.increment, truth, "release", args.evidence)
    for p in extra:
        remember(p)
    if evidence:
        truth["related"] = recommendations(frozen.values())
    cmd = target.command(
        [
            "bash",
            "-ec",
            "set -o pipefail; site/ops/compose.sh exec -T site /app/server --release-archive | gzip -1",
        ]
    )
    start = monotonic()
    count = images = choices = blocks = 0
    adequate = exact_wide = common = 0
    alternate = small = corrected = 0
    with subprocess.Popen(
        cmd, cwd=BASE, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as child:
        try:
            with gzip.GzipFile(fileobj=child.stdout) as stream:
                for raw in stream:
                    row = json.loads(raw)
                    ident = row["id"]
                    assert row["live"] == 1
                    post = frozen.pop(ident)
                    blocks += len(post.get("bodyText", ()))
                    checks = []
                    try:
                        for amp in (False, True):
                            html = row["amp" if amp else "html"]
                            checks.append(inspect(post, amp, html, truth, release=True))
                            verify_tags(html, amp, post["doc"]["author"].strip(), settings)
                        assert checks[0] == checks[1]
                        if evidence:
                            evidence.add(ident, checks[0][2])
                    except Exception as exc:
                        raise RuntimeError(
                            f"Release comparison failed for post {ident}, AMP {amp}"
                        ) from exc
                    if featured := post["doc"].get("featured"):
                        _, w, h = truth["photos"][featured]
                        adequate += int(w >= 1200 and w * h > 300_000)
                        exact_wide += int(w * 9 == h * 16)
                    else:
                        common += 1
                    # inspect() verified both actual HTML variants against the retained
                    # attachment and the independent, original social card for this story.
                    card = truth["reference"].get(ident, {}).get("picture")
                    if card:
                        alternate += 1
                        corrected += int("display" in card)
                        width, height = card["width"], card["height"]
                        small += int(width < 1200 or width * height <= 300_000)
                    count += 1
                    images += checks[0][1]
                    choices += row["html"].count("<picture>")
                    print(json.dumps({"id": ident, "html": row["amp"]}, ensure_ascii=False))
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
            assert child.wait(timeout=20) == 0
        finally:
            if child.poll() is None:
                child.kill()
    assert not frozen and count == 10389 + len(extra)
    if evidence:
        evidence.finish(count)
        print(blocks, "ordered text and caption blocks per release format", file=sys.stderr)
    print(
        "Cover inventory. At least 1200px and over 300k pixels",
        adequate,
        "exact 16x9",
        exact_wide,
        "WP fallback cards",
        common,
        file=sys.stderr,
    )
    print(
        "Separate OG and Twitter cards",
        alternate,
        "below large-image dimensions",
        small,
        "intrinsic-size corrections",
        corrected,
        file=sys.stderr,
    )
    print(
        count * 2,
        "complete release documents with metadata, publisher tags, ad slots and",
        images,
        "inline images per format OK, verified picture elements including cards",
        choices,
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
