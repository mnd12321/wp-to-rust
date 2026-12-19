"""Disposable gallery eligibility, metadata fallbacks and conditional XML reads."""

import os
from xml.etree import ElementTree as ET

from http_check import check, png, req, upload
from media_http import get


def document(path):
    raw, headers = get(path)
    tag = headers["etag"]
    assert tag.startswith('W/"') and tag.endswith('"')
    for match in (tag, "*", '"miss", ' + tag[2:]):
        for method in ("GET", "HEAD"):
            empty, cached = get(path, 304, method, **{"If-None-Match": match})
            assert not empty and cached["etag"] == tag
    assert get(path, **{"If-None-Match": '"stale"'})[0] == raw
    return ET.fromstring(raw), tag


def update(item, number, size):
    return check(
        "PUT",
        f"/api/media/{item['id']}",
        dict(
            version=item["version"],
            alt="대체 & 제목" if number == 0 else "",
            caption="사진 설명" if number < 2 else "",
            description="한" * size,
            credit="취재팀" if number == 0 else "",
        ),
    )


def main():
    assert os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    images = [
        update(upload(png(221 + i), name=f"gallery-{i}.png"), i, 199 if i == 3 else 200)
        for i in range(4)
    ]
    doc = {
        "title": "사진 기사",
        "author": "기자",
        "category": "car",
        "tags": ["화보"],
        "slug": "gallery-sample",
        "featured": images[0]["id"],
        "blocks": [{"kind": "paragraph", "html": "사진 기사 본문"}]
        + [{"kind": "image", "asset": p["id"]} for p in [images[0], *images]],
    }
    article = check("POST", "/api/articles", req(doc, "publish"))
    path = "/feed/mdfeed/"
    first, old = document(path)
    assert not first.findall("./channel/item")
    update(images[3], 3, 200)
    last, new = document(path)
    assert old != new and get(path, **{"If-None-Match": old})[1]["etag"] == new
    (entry,) = last.findall("./channel/item")
    assert entry.findtext("guid") == str(article["id"])
    assert entry.findtext("pubDate").endswith("+09:00")
    assert entry.findtext("{http://purl.org/dc/terms/}modified").endswith("+09:00")
    items = entry.findall("{*}group/{*}content")
    assert [i.findtext("{*}title") for i in items] == [
        "대체 & 제목",
        "사진 설명",
        "gallery-2.png",
        "gallery-3.png",
    ]
    assert [i.findtext("{*}credit") for i in items] == ["취재팀", "기자", "기자", "기자"]
    assert all(i.findtext("{*}description") == "한" * 200 for i in items)
    assert len({i.attrib["url"] for i in items}) == 4
    for path in ("/feed/", "/feed/csfeed/", "/feed/atom/", "/news-sitemap.xml", "/sitemap_index.xml"):
        document(path)
    print("Gallery eligibility, deduplication, title and credit fallbacks, XML GET/HEAD validators OK")


if __name__ == "__main__":
    main()
