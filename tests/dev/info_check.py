"""Synthetic policy/about/consent routes. Only an isolated test project may be changed."""

import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

from http_check import check
from media_http import get

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from ingest import apply
from target import Target, TransferError

PAGES = ("about", "contact", "privacy", "terms", "youthpolicy", "editorial-guidelines")
ORIGIN = "https://econmingle.com"


def fixture(t):
    photo, fingerprint = t.sql("SELECT path,path_hash FROM wp_image_routes ORDER BY path LIMIT 1").split(
        "|"
    )
    stamp = "2025-01-01T00:00:00+00:00"
    location = {
        "kml": '<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document/></kml>',
        "modified": stamp,
    }
    pages = []
    for n, slug in enumerate(PAGES, 9_500_001):
        path = f"/{slug}/"
        media = slug == "about"
        contact = slug == "contact"
        events = [["open", "p"], ["text", "<script>unsafe()</script> & 인용"], ["close", "p"]]
        if contact:
            events.extend(
                [
                    ["contact", ""],
                    ["text", "\n[rank_math_contact_info]\n"],
                    ["open", "p"],
                    ["close", "p"],
                ]
            )
        if media:
            events.append(["image", ""])
        contents = {
            "title": "문서 " + str(n),
            "events": events,
            "image": {"src": photo, "width": 11, "height": 7, "alt": "설명"} if media else None,
            "consent": "안내 문구\\n동의" if contact else "",
            "meta": {"og:url": ORIGIN + path, "og:title": slug},
        }
        pages.append(
            {
                "id": n,
                "path": path,
                "published": stamp,
                "modified": stamp,
                "image": photo if media else None,
                "references": [fingerprint],
                "contents": contents,
            }
        )
    return {"pages": pages, "location": location}


def main():
    t = Target("disposable")
    fixture_data = fixture(t)
    check("GET", "/page-sitemap.xml", status=404)
    check("GET", "/locations.kml", status=404)
    assert b"/privacy/" not in check("GET", "/")
    broken = json.loads(json.dumps(fixture_data))
    broken["pages"][0]["references"] = ["0" * 64]
    try:
        apply(t, "info.sql", [broken])
    except TransferError:
        pass
    else:
        raise AssertionError("unknown image registered")
    assert apply(t, "info.sql", [fixture_data]) == 7
    assert apply(t, "info.sql", [fixture_data]) == 0
    broken["pages"][0]["references"] = fixture_data["pages"][0]["references"]
    broken["pages"][0]["contents"]["title"] = "다른 문서"
    try:
        apply(t, "info.sql", [broken])
    except TransferError:
        pass
    else:
        raise AssertionError("conflicting page allowed")
    assert b"/privacy/" in check("GET", "/")
    for n, slug in enumerate(PAGES, 9_500_001):
        url = f"/{slug}/"
        assert check("GET", url[:-1], status=301) == url
        assert check("GET", url + "amp/", status=301) == url + "?amp=1"
        assert check("GET", f"/?page_id={n}", status=301) == url
        assert check("GET", f"/?p={n}", status=301) == url
        assert check("GET", f"/index.php?p={n}&amp=1", status=301) == url + "?amp=1"
        assert check("GET", f"/index.php?page_id={n}&amp=1", status=301) == url + "?amp=1"
        for amp in (True, False):
            body = check("GET", url + ("?amp=1" if amp else "")).decode()
            assert "<script>unsafe()" not in body and "&lt;script&gt;unsafe()" in body
            assert f'<link rel="canonical" href="{ORIGIN}{url}">' in body
            assert f'<link rel="shortlink" href="{ORIGIN}/?p={n}">' in body
            assert ('rel="amphtml"' in body) != amp
            content = body.split('<div class="policy">', 1)[1].split("</article>", 1)[0]
            assert "[rank_math_contact_info]" not in body
            assert "<p></p>" not in content
            assert content.count("문의 양식 열기") == int(slug == "contact" and amp)
            assert content.count("<amp-img ") == int(slug == "about" and amp)
            assert body.count("<amp-img ") == (3 + int(slug == "about") if amp else 0)
            assert ('id="contact-form"' in body) == (slug == "contact" and not amp)
    assert check("GET", "/locations.kml").decode() == fixture_data["location"]["kml"]
    links = {n.findtext("{*}loc") for n in ET.fromstring(check("GET", "/sitemap_index.xml"))}
    for name, count in [("page", 7), ("local", 1)]:
        url = "/" + name + "-sitemap.xml"
        assert ORIGIN + url in links
        body, headers = get(url)
        assert len(ET.fromstring(body)) == count
        get(url, 304, **{"If-None-Match": headers["etag"]})
    for p in ("main", "news", "video"):
        sheet = f"/{p}-sitemap.css"
        css, h = get(sheet)
        assert h["content-type"] == "text/css; charset=utf-8"
        assert b"@namespace s " in css and b"@import" not in css
        assert ("최근 48시간" in css.decode()) == (p == "news")
        get(sheet, 304, **{"If-None-Match": h["etag"]})
        xml = {"main": "/sitemap_index.xml", "news": "/news-sitemap.xml", "video": "/video-sitemap.xml"}
        if p != "video":  # the video fixture is installed later
            data = check("GET", xml[p])
            assert data.count(b"<?xml-stylesheet") == 1
            assert f'<?xml-stylesheet type="text/css" href="{sheet}"?>'.encode() in data
            assert b"text/xsl" not in data
        style = check("GET", f"/{p}-sitemap.xsl")
        assert ET.fromstring(style).tag == "{http://www.w3.org/1999/XSL/Transform}stylesheet"
    data = {
        "name": "모의 접수",
        "email": "@".join(("check", "example.invalid")),
        "message": "문의",
        "consent": True,
    }
    for field, value in [
        ("name", " "),
        ("name", "a\nb"),
        ("email", "x"),
        ("email", "a@a.b\r\nbcc:y"),
        ("message", " "),
        ("message", "가" * 5001),
        ("consent", False),
    ]:
        check("POST", "/api/contact-test", {**data, field: value}, 422)
    check("POST", "/api/contact-test", data, 403, headers={})
    assert check("POST", "/api/contact-test", data) == {"valid": True, "saved": False, "sent": False}
    print(
        "Information page, local map, conditional reads, two import guards and dry-run consent checks OK"
    )


if __name__ == "__main__":
    main()
