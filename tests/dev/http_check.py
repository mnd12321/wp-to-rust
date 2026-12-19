"""Integration checks on a fresh disposable Compose app over loopback only."""

from http.client import HTTPConnection
import datetime as dt, json, struct, uuid, zlib, os
from xml.etree import ElementTree as ET
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
from media_http import media_response

PORT = 4281
BASE = f"http://127.0.0.1:{PORT}"
HEADERS = {"Origin": BASE, "X-Econ-Editor": "1"}


def check(method, path, data=None, status=200, headers=None):
    client = HTTPConnection("127.0.0.1", PORT, timeout=15)
    sent = dict(HEADERS if headers is None else headers)
    if isinstance(data, dict):
        sent["Content-Type"] = "application/json"
        data = json.dumps(data, ensure_ascii=False).encode()
    client.request(method, path, data, headers=sent)
    reply = client.getresponse()
    body = reply.read()
    h = dict((k.lower(), v) for k, v in reply.getheaders())
    client.close()
    expected = status if isinstance(status, tuple) else (status,)
    assert reply.status in expected, (method, path, reply.status, body[:140])
    assert "noindex" in h["x-robots-tag"] and "no-store" in h["cache-control"], h.keys()
    if "json" in h.get("content-type", ""):
        return json.loads(body)
    if status == 301:
        return h["location"]
    return body


def upload(data, expected=200, name="서울 사진.png", mime="image/png"):
    start = f'--filetest\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
    return check(
        "POST",
        "/api/media",
        start + data + b"\r\n--filetest--\r\n",
        expected,
        dict(HEADERS, **{"Content-Type": "multipart/form-data; boundary=filetest"}),
    )


def png(color):
    def part(key, s):
        return struct.pack(">I", len(s)) + key + s + struct.pack(">I", zlib.crc32(key + s))

    return (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", struct.pack(">2I5B", 2, 1, 8, 2, 0, 0, 0))
        + part(b"IDAT", zlib.compress(bytes([0, color, 12, 100] * 1 + [0, 0, 80])))
        + part(b"IEND", b"")
    )


def req(doc, action="save", post=None, when=""):
    return {
        "doc": doc,
        "id": post and post["id"],
        "base": post["version"] if post else 0,
        "action": action,
        "when": when,
        "request": str(uuid.uuid4()),
    }


def main():
    assert os.environ.get("ECON_INTEGRATION_TEST") == "disposable", "requires separate test stack"
    check("GET", "/health")
    check("GET", "/health", headers={"Host": "invalid.example"}, status=403)
    check("POST", "/api/articles", {}, headers={}, status=403)
    check(
        "POST",
        "/api/articles",
        {},
        headers={"Origin": "https://invalid.example", "X-Econ-Editor": "1"},
        status=403,
    )
    check("GET", "/wp-admin/", status=404)
    for gone in [
        "/?p=9031",
        "/index.php?p=10496&x=1",
        "/entertainment/bmw-i7-mdrive50/amp/",
        "/entertainment/namjin-past-news?amp=1",
    ]:
        check("GET", gone, status=410)
    assert (
        check("GET", "/realestate/lotto-apartment-in-dontan-old/", status=301)
        == "/economy/lotto-apartment-in-dontan/"
    )
    assert (
        check("GET", "/uncategorized/highest-number-of-recalls-ever-this-year/", status=301)
        == "/car/highest-number-of-recalls-ever-this-year/"
    )
    assert b"Disallow: /" in check("GET", "/robots.txt")
    assert check("GET", "/api/articles")["total"] == 0
    upload(b"<svg/>", 422)
    media = [upload(png(n), name=f"서울 사진 {n}.png") for n in range(1, 7)]
    assert len({m["id"] for m in media}) == 6
    assert upload(png(1))["id"] == media[0]["id"]
    assert check("GET", "/api/media")["total"] == 6
    first = media[0]
    assert check("GET", first["url"]).startswith(b"\x89PNG")
    assert check("GET", first["thumb"]).startswith(b"RIFF")
    for asset in ("url", "thumb"):
        media_response(first[asset])
    check(
        "POST",
        "/api/articles",
        req(
            {
                "blocks": [
                    {
                        "kind": "image",
                        "asset": first["id"],
                        "variant": "/wp-content/uploads/2025/11/orphan-400x200.png",
                    }
                ]
            }
        ),
        422,
    )
    metadata = {
        "version": 1,
        "alt": "강변 풍경",
        "caption": "사진 한 장",
        "credit": "취재팀",
        "description": "제휴 설명",
    }
    saved = check("PUT", "/api/media/" + str(first["id"]), metadata)
    assert (
        saved["alt"] == "강변 풍경"
        and saved["description"] == "제휴 설명"
        and saved["caption"] == "사진 한 장"
    )
    check("PUT", "/api/media/" + str(first["id"]), metadata, status=409)
    print("Private access, 6 photos, metadata, duplicate and stale writes OK", flush=True)
    check("POST", "/api/articles", req({"title": "제목만"}, "publish"), 422)
    check("POST", "/api/articles", req({"blocks": [{"kind": "image", "asset": 765432}]}), 422)
    check("POST", "/api/articles", req({"blocks": [{"kind": "legacy", "sourceKey": "0" * 64}]}), 422)
    doc = {
        "title": "서울 새 소식 <시범>",
        "slug": "서울-소식",
        "category": "economy",
        "author": "편집국",
        "featured": first["id"],
        "tags": ["경제", "서울"],
        "seoDescription": "첫 검색 설명",
        "blocks": [
            {"kind": "paragraph", "html": "안녕하세요 <b>첫 본문</b><script>attack()</script>"},
            {
                "kind": "image",
                "asset": first["id"],
                "alt": "서울 강변",
                "caption": "오전 풍경",
                "credit": "취재팀",
            },
        ],
    }
    preview = "/api/search-preview"
    before = check("GET", "/api/articles")["total"]
    check("POST", preview, doc, 403, {})
    check("POST", preview, dict(doc, slug="bad/slug"), 422)
    rendition = check("POST", preview, doc)
    assert rendition["title"] == doc["title"] and rendition["description"] == "첫 검색 설명"
    assert rendition["path"] == "/economy/" + quote(doc["slug"]).lower() + "/"
    auto = check(
        "POST", preview, dict(doc, seoDescription="%excerpt%", slug="", seoTitle=" 직접 쓴 제목 ")
    )
    assert auto == {"path": "", "title": "직접 쓴 제목", "description": "안녕하세요 첫 본문"}
    assert check("GET", "/api/articles")["total"] == before
    cmd = req(doc)
    post = check("POST", "/api/articles", cmd)
    assert post["version"] == 1 and post["status"] == "draft"
    assert check("POST", "/api/articles", cmd) == post
    check("POST", "/api/articles", dict(cmd, action="publish"), 409)
    key = post["id"]
    item = "/api/articles/" + str(key)
    assert check("GET", item)["doc"]["title"] == doc["title"]
    assert check("GET", "/api/articles?q=" + quote("서울"))["total"] == 1
    assert check("GET", "/api/articles?status=published")["total"] == 0
    path = "/economy/" + quote("서울-소식").lower() + "/"
    check("GET", path, status=404)
    check("GET", "/?p=" + str(key), status=404)
    page = check("GET", "/preview/" + str(key)).decode()
    assert "첫 본문" in page and "오전 풍경" in page and "attack()" not in page and "<시범>" not in page
    static_amp = check("GET", "/preview/" + str(key) + "?amp=1").decode()
    assert (
        "AMP 정적 미리보기" in static_amp
        and "<img " in static_amp
        and "cdn.ampproject.org" not in static_amp
    )
    operation = req(doc, "publish", post)
    with ThreadPoolExecutor(6) as workers:
        replies = list(workers.map(lambda _: check("POST", "/api/articles", operation), range(6)))
    live = replies[0]
    assert all(x == live for x in replies) and live["version"] == 2
    assert check("POST", "/api/articles", operation) == live
    check("POST", "/api/articles", dict(operation, base=2), 409)
    print("Six concurrent publications, same-ID retry and conflict OK", flush=True)
    assert live["status"] == "published" and live["livePath"] == path
    check("POST", "/api/articles", req(doc, "save", post), 409)
    page = check("GET", path).decode()
    assert "첫 본문" in page and "서울 강변" in page and "첫 검색 설명" in page and "NewsArticle" in page
    assert 'rel="amphtml"' in page and "https://econmingle.com" + path in page
    assert check("GET", "/?p=" + str(key), status=301) == path
    assert check("GET", path[:-1], status=301) == path
    assert check("GET", path + "amp/", status=301) == path + "?amp=1"
    attribution="utm_source=news&utm_medium=social&utm_campaign="+quote("신차")+"&gclid=Abcd-1_2"
    short="/?p="+str(key)+"&"+attribution+"&url=https%3A%2F%2Fexample.org&preview_nonce=private"
    assert check("GET",short,status=301) == path+"?"+attribution
    assert check("GET",path+"amp/?"+attribution,status=301) == path+"?amp=1&"+attribution
    assert check("GET",path[:-1]+"?utm_source=%0aBad%3A%20value",status=301) == path
    assert 'rel="canonical" href="https://econmingle.com'+path+'"' in check("GET",path+"?"+attribution).decode()
    amp = check("GET", path + "?amp=1").decode()
    assert "<html amp" in amp and "<amp-img" in amp and 'rel="canonical"' in amp
    assert "첫 본문" in check("GET", "/economy/" + quote("서울-소식") + "/").decode()
    for where in ["/", "/category/economy/", "/?s=" + quote("서울"), "/tag/" + quote("경제") + "/"]:
        assert "새 소식" in check("GET", where).decode()
    for nowhere in ["/?s=nothing", "/page/2/", "/no-such-path", "/economy/unpublished/", "/car//"]:
        check("GET", nowhere, status=404)
    assert "첫 본문" in check("GET", path + "comment-page-1/").decode()
    assert check("GET", "/api/media?ids=" + str(first["id"]))["total"] == 1
    assert check("GET", "/api/media?q=" + quote("취재팀"))["total"] == 1
    assert check("GET", "/api/media/" + str(first["id"]))["version"] == 2
    check("POST", "/api/articles", req(doc, "publish"), 409)
    print("Draft visibility, preview, authorization, canonical and AMP path OK", flush=True)
    edited = dict(doc, title="바뀐 원고", slug="updated")
    v3 = check("POST", "/api/articles", req(edited, "save", live))
    assert "바뀐 원고" not in check("GET", path).decode()
    assert "바뀐 원고" in check("GET", "/preview/" + str(key)).decode()
    assert len(check("GET", item + "/versions")) == 3
    assert check("GET", item + "/versions/1")["doc"]["title"] == doc["title"]
    v4 = check("POST", "/api/articles", req(edited, "publish", v3))
    assert check("GET", path, status=301) == "/economy/updated/"
    assert "바뀐 원고" in check("GET", "/economy/updated/").decode()
    assert check("GET", "/feed", status=301) == "/feed/"
    for xml in ["/feed/", "/sitemap_index.xml", "/post-sitemap1.xml", "/news-sitemap.xml"]:
        root = ET.fromstring(check("GET", xml))
        if xml.startswith("/feed"):
            assert len(root.findall("./channel/item")) == 1
            assert root.findtext("./channel/item/guid") == "https://econmingle.com/?p=" + str(key)
    atom = ET.fromstring(check("GET", "/feed/atom/"))
    assert len(atom.findall("{*}entry")) == 1
    assert ET.fromstring(check("GET", "/feed/csfeed/")).findtext("./channel/item/guid") == str(key)
    assert ET.fromstring(check("GET", "/feed/mdfeed/")).find("./channel/item") is None
    v5 = check("POST", "/api/articles", req(edited, "unpublish", v4))
    check("GET", "/economy/updated/", status=404)
    check("POST", "/api/articles", req(edited, "schedule", v5, "2000-01-01T12:00"), 422)
    later = (dt.datetime.now(dt.timezone(dt.timedelta(hours=9))) + dt.timedelta(days=1)).strftime(
        "%Y-%m-%dT%H:%M"
    )
    v6 = check("POST", "/api/articles", req(edited, "schedule", v5, later))
    assert v6["status"] == "scheduled"
    assert check("GET", "/api/articles?status=scheduled")["total"] == 1
    v7 = check("POST", "/api/articles", req(edited, "cancel", v6))
    assert v7["status"] == "draft" and not v7["scheduledAt"]
    v8 = check("POST", "/api/articles", req(edited, "trash", v7))
    assert check("GET", "/api/articles")["total"] == 0
    assert check("GET", "/api/articles?status=trash")["total"] == 1
    v9 = check("POST", "/api/articles", req(edited, "restore", v8))
    assert v9["status"] == "draft" and not v9["livePath"]
    v10 = check(
        "POST",
        "/api/articles",
        req(dict(edited, title="취소될 예약", slug="discarded"), "schedule", v9, later),
    )
    v11 = check("POST", "/api/articles", req(edited, "schedule", v10, later))
    v12 = check("POST", "/api/articles", req(dict(edited, title="미발행 새 초안"), "save", v11))
    assert v12["scheduledVersion"] == v11["version"] and v12["version"] == 12
    assert "미발행 새 초안" in check("GET", "/preview/" + str(key)).decode()
    check("GET", "/economy/discarded/", status=404)
    print("Version restore data, redirect, XML, cancellation and trash OK", flush=True)


if __name__ == "__main__":
    main()
