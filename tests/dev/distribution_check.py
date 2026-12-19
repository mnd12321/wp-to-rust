"""Exercise only synthetic feed settings on a disposable site."""

import os
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

from http_check import check, png, req, upload
from media_http import get


def main():
    assert os.environ["ECON_INTEGRATION_TEST"] == "disposable" and os.environ["ECON_LOOP_PORT"] == "4281"
    assert os.environ["ECON_TEST_RUN"].isdecimal()
    path = "/api/distribution"
    title = "배포 점검 " + uuid.uuid4().hex[:10]
    logo = upload(png(167), name="partner-test.png")
    logo = check(
        "PUT",
        f"/api/media/{logo['id']}",
        dict(
            version=logo["version"],
            caption="사진 설명 & 출처",
            credit="",
            alt="대표 이미지",
            description="",
        ),
    )
    doc = dict(
        title=title,
        slug="feed-" + uuid.uuid4().hex[:10],
        author="기자",
        category="car",
        tags=["테스트", "과일"],
        featured=logo["id"],
        blocks=[
            dict(kind="paragraph", html="보존할 본문입니다. " * 25),
            dict(kind="image", asset=logo["id"]),
        ],
    )
    first = check("POST", "/api/articles", req(doc, "publish"))
    aid = first["id"]
    guid = str(aid)
    url = path + "/" + guid
    article = "/car/" + doc["slug"] + "/"

    def rule():
        return check("GET", url)

    def write(mode, head="", version=0, live=1, status=200):
        return check("POST", url, dict(live=live, version=version, mode=mode, headline=head), status)

    def entries(channel):
        b, h = get(channel)
        xml = ET.fromstring(b)
        return {i.findtext("guid").split("=")[-1]: i for i in xml.findall("./channel/item")}, h["etag"]

    def count():
        return (
            subprocess.check_output(
                [
                    "site/ops/psql.sh",
                    "-qAtc",
                    f"SELECT count(*) FROM distribution_changes WHERE article_id={int(aid)}",
                ]
            )
            .decode()
            .strip()
        )

    cs = "/feed/csfeed/"
    assert rule()["mode"] == "default" and rule()["version"] == 0 and count() == "0"
    assert check("GET", path + "?q=" + guid)["items"][0]["id"] == aid
    assert aid not in [x["id"] for x in check("GET", path + "?filter=changed")["items"]]
    orig, etag = entries(cs)
    assert orig[guid].findtext("title") == title
    assert orig[guid].find("{*}content").get("medium") == "image"
    assert orig[guid].findtext("{*}encoded").count("<img ") == 2
    assert orig[guid].findtext("description").startswith("사진 설명 &amp; 출처 보존할")
    assert orig[guid].findtext("description").endswith("Read more</a></p>")
    assert f'href="https://econmingle.com{article}#more-{aid}"' in orig[guid].findtext("description")
    [atom] = [
        node
        for node in ET.fromstring(get("/feed/atom/")[0]).findall("{*}entry")
        if node.findtext("{*}id") == "https://econmingle.com/?p=" + guid
    ]
    assert [c.get("term") for c in atom.findall("{*}category")] == ["자동차", "과일", "테스트"]
    assert atom.findtext("{*}summary") == orig[guid].findtext("description")
    assert atom.findtext("{*}total") == "0"
    assert atom.findall("{*}link")[-1].get("href").endswith(article + "feed/atom/")
    assert not ET.fromstring(get(article + "feed/atom/")[0]).findall("{*}entry")
    for invalid in ("invalid", "REMOVE", ""):
        write(invalid, status=422)
    for bad in ("<b>제목</b>", "줄\n바꿈", "제목\x01", "x" * 301):
        write("default", bad, status=422)
    write("remove", "남는 제목", status=422)
    write("remove", live=2, status=409)
    headline = "제휴 & 언론사 단독"
    assert write("expire", headline)["version"] == 1
    assert rule()["mode"] == "expire" and rule()["headline"] == headline
    assert check("GET", path + "?filter=changed")["items"][0]["id"] == aid
    assert count() == "1"
    assert write("expire", headline, 1)["version"] == 1 and count() == "1"
    write("default", version=0, status=409)
    expired, etag2 = entries(cs)
    assert etag2 != etag and expired[guid].findtext("title") == headline
    valid = "{http://purl.org/dc/terms/}valid"
    end = expired[guid].findtext(valid)
    assert end.startswith("end=") and end.endswith("+0900; scheme=W3C-DTF")
    dt = datetime.strptime(end[4:].split(";")[0], "%Y-%m-%dT%H:%M:%S%z")
    assert timedelta(seconds=3590) < datetime.now(timezone.utc) - dt < timedelta(hours=1, minutes=1)
    assert get(cs, 304, **{"If-None-Match": etag2})[0] == b""
    assert entries("/feed/")[0][guid].find(valid) is None
    assert entries("/feed/")[0][guid].findtext("title") == title
    assert write("remove", version=1)["version"] == 2
    for channel in (
        cs,
        "/feed/",
        "/feed/rss2/",
        "/category/car/feed/",
        "/feed/atom/",
        "/category/car/feed/atom/",
    ):
        body, _ = get(channel)
        assert (
            title.encode() not in body and article.encode() not in body and headline.encode() not in body
        )
    for target in [article, article + "?amp=1", "/category/car/"]:
        body, _ = get(target)
        assert title.encode() in body and headline.encode() not in body

    def submit(value):
        try:
            ok = write("default", value, 2)
            assert ok["version"] == 3
            return True
        except AssertionError as e:
            if "409" not in str(e):
                raise
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(submit, ["새 제목", "다른 제목"])) == 1
    assert count() == "3"
    assert entries(cs)[0][guid].findtext("title") == rule()["headline"]
    saved = check("POST", "/api/articles", req(dict(doc, title="임시 저장"), "save", first))
    assert rule()["live"] == 1 and rule()["title"] == title and "임시 저장" not in str(rule())
    newer = check("POST", "/api/articles", req(doc, "publish", saved))
    write("remove", version=3, status=409)
    assert write("default", version=3, live=newer["version"])["version"] == 4
    assert entries(cs)[0][guid].findtext("title") == title
    assert len(rule()["history"]) == 4
    check("POST", "/api/articles", req(doc, "unpublish", newer))
    check("GET", url, status=404)
    write("remove", version=4, live=newer["version"], status=404)
    assert guid not in entries(cs)[0]
    print(
        "Feed exclusion and expiry, title, KST, stale edits, concurrent changes and anonymous visibility OK",
        flush=True,
    )


if __name__ == "__main__":
    main()
