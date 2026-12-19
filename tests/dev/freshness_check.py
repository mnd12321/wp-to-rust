"""Revalidate warm readers through the actual scheduler, a revision and withdrawal."""

import os
import sys
import time
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as XML

from http_check import check, png, req, upload
from media_http import get

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target

INDEX = "/sitemap_index.xml"
POST = "/post-sitemap1.xml"
NEWS = "/news-sitemap.xml"
FEEDS = (
    "/feed/",
    "/feed/rss2/",
    "/feed/atom/",
    "/feed/csfeed/",
    "/category/car/feed/",
    "/category/car/feed/atom/",
)
ROUTES = (INDEX, POST, NEWS, *FEEDS)
SLUG = "scheduled-freshness"
STORY = f"/car/{SLUG}/"


def revalidate(ledger, visible, title=None, *, transition=False):
    for path in ROUTES:
        old = ledger.get(path)
        raw, h = get(path)
        XML.fromstring(raw)
        tag = h["etag"]
        assert tag == 'W/"' + sha256(raw).hexdigest() + '"', path
        if path != INDEX:
            assert (STORY.encode() in raw) == visible, path
            if title is not None and path != POST:
                assert title.encode() in raw, path
        # Verify the body as well as the validator. Index dates and a lastmod
        # rounded to seconds can legitimately stay identical for quick edits.
        if old:
            changed = tag != old
            if transition and path != INDEX:
                assert changed, ("stale validator", path)
            for method in ["HEAD", "GET"]:
                payload, headers = get(path, 200 if changed else 304, method, **{"If-None-Match": old})
                assert headers["etag"] == tag and payload == (
                    raw if changed and method == "GET" else b""
                ), path
        empty, now = get(path, 304, **{"If-None-Match": tag})
        assert not empty and now["etag"] == tag
        ledger[path] = tag
    for path in ("/", "/?amp=1", "/category/car/", "/category/car/?amp=1"):
        assert (STORY.encode() in get(path)[0]) == visible, path
    for path in (STORY, STORY + "?amp=1"):
        page, _ = get(path, 200 if visible else 404)
        if visible:
            assert title.encode() in page


def run():
    if (
        not __debug__
        or os.environ.get("ECON_INTEGRATION_TEST") != "disposable"
        or os.environ.get("ECON_LOOP_PORT") != "4281"
    ):
        raise RuntimeError("Disposable rehearsal only")
    sql = Target("disposable").sql
    media = upload(png(241), name="scheduled-cover.png")
    doc = dict(
        title="예약 갱신 첫 기사",
        author="편집국",
        category="car",
        slug=SLUG,
        tags=["시장 동향"],
        featured=media["id"],
        blocks=[dict(kind="paragraph", html="조건부 요청 시험")],
    )
    saved = check("POST", "/api/articles", req(doc))
    future = (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    queued = check("POST", "/api/articles", req(doc, "schedule", saved, future))
    ledger = {}
    revalidate(ledger, False)
    ident = int(saved["id"])
    sql(f"UPDATE articles SET due=now()-interval '1 second' WHERE id={ident} AND planned IS NOT NULL")
    for _ in range(70):
        live = check("GET", f"/api/articles/{ident}")
        if live.get("liveVersion") == queued["scheduledVersion"]:
            break
        time.sleep(0.25)
    else:
        raise AssertionError("Scheduled publish did not complete")
    revalidate(ledger, True, doc["title"], transition=True)
    changed = dict(doc, title="예약 갱신 수정 기사")
    published = check("POST", "/api/articles", req(changed, "publish", live))
    revalidate(ledger, True, changed["title"])
    check("POST", "/api/articles", req(changed, "unpublish", published))
    revalidate(ledger, False, transition=True)
    print(
        "Warm home, category, AMP, 6 feeds and 3 sitemaps, previous ETags across schedule, revision and withdrawal OK"
    )


if __name__ == "__main__":
    run()
