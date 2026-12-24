"""Synthetic comments on the private stack. No visitor data."""

import os, sys, uuid
from xml.etree import ElementTree as ET
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from http_check import check
from import_check import FIRST

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from ingest import apply
from target import Target, TransferError


def dataset():
    at = datetime(2024, 1, 1, tzinfo=timezone.utc)

    def item(i, parent=0):
        return dict(
            id=i,
            article=FIRST,
            parent=parent,
            sourceParent=parent,
            author="독자" if i % 2 else "",
            content=f"공개 의견 {i} <b>문자</b> https://example.org",
            published=(at + timedelta(hours=i)).isoformat(),
        )

    rows = [item(i) for i in range(1, 14)] + [item(14, 13), item(15, 14)]
    rows[1]["sourceParent"] = 999
    return [
        dict(article=FIRST, open=True, total=len(rows), items=rows),
        dict(article=FIRST + 1, open=False, total=0, items=[]),
    ]


def post(article=FIRST, parent=0, content="독자 댓글", expected=202, **opts):
    payload = dict(
        article=article, parent=parent, content=content, request=str(uuid.uuid4()), website=""
    )
    return check("POST", "/api/reader/comments", dict(payload, **opts), expected)


def change(item, action, status=200):
    return check(
        "POST", f"/api/comments/{item['id']}", dict(action=action, version=item["version"]), status
    )


def run():
    assert __debug__ and os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    t = Target("disposable")
    rows = dataset()
    epoch = "SELECT epoch FROM reader_freshness"
    original_epoch = int(t.sql(epoch))
    assert apply(t, "comments.sql", rows) == 15
    assert int(t.sql(epoch)) > original_epoch
    link = "/car/staging-9100021/attachment/picture/"
    special = dict(
        id=30,
        article=FIRST,
        asset=782,
        path=link,
        guid="https://econmingle.com/wp-content/uploads/2024/01/photo.png",
        author="",
        content="첨부 댓글",
        caption="사진에 대한 익명의 댓글",
        published="2024-03-01T00:00:00Z",
        link="https://econmingle.com" + link + "#comment-30",
    )
    assert apply(t, "attachment_comment.sql", [special]) == 1
    assert apply(t, "attachment_comment.sql", [special]) == 0
    steady = t.sql(epoch)
    assert apply(t, "comments.sql", rows) == 0
    assert t.sql(epoch) == steady
    path = check("GET", f"/api/articles/{FIRST}")["livePath"]
    assert check("GET", link, status=301) == path
    assert check("GET", link + "comment-page-1/", status=301) == path
    assert check("GET", "/comments/feed", status=301) == "/comments/feed/"
    assert "첨부 댓글" in check("GET", "/comments/feed/").decode()
    assert "첨부 댓글" not in check("GET", path + "feed/").decode()
    for link, total in [("/comments/feed/atom/",16),(path+"feed/atom/",15)]:
        feed=ET.fromstring(check("GET",link))
        entries=feed.findall("{*}entry")
        assert len(entries)==total
        assert len({entry.findtext("{*}id") for entry in entries})==total
        assert all(entry.find("{*}content").attrib == {"type":"text"} for entry in entries)
    page = check("GET", path).decode()
    assert 'id="comment-13"' in page and 'id="comment-15"' in page and 'id="comment-2"' not in page
    assert page.index('id="comment-13"') < page.index('id="comment-14"') < page.index('id="comment-15"')
    assert "공개 의견 14 &lt;b&gt;문자&lt;/b&gt;" in page and 'href="https://example.org' not in page
    old = check("GET", path + "comment-page-1/").decode()
    assert 'id="comment-2"' in old and 'id="comment-13"' not in old
    assert 'rel="canonical" href="https://econmingle.com' + path + '"' in old
    check("GET", path + "comment-page-3/", status=404)
    assert check("GET", path + "comment-page-2/amp/", status=301) == path + "comment-page-2/?amp=1"
    amp = check("GET", path + "comment-page-2/?amp=1").decode()
    assert 'id="comment-14"' in amp and 'id="response-form"' not in amp
    group = check("GET", f"/api/reader/comments?article={FIRST}")
    assert group["total"] == 15 and group["more"]
    assert [i["id"] for i in group["items"] if not i["parent"]] == [13, 12, 11, 10, 9]
    assert [
        i["id"] for i in check("GET", f"/api/reader/comments?article={FIRST}&offset=5")["items"]
    ] == [8, 7, 6, 5, 4]
    post(FIRST + 1, expected=403)
    post(parent=15, expected=422)
    post(parent=9898, expected=422)
    post(content="📰 ✨", expected=422)
    post(content="가" * 101, expected=422)
    for field in ["contact" + "@" + "example.org", "010-" + "0000-" + "0000", "192.0." + "2.1"]:
        post(content="테스트 " + field, expected=422)
    post(website="spam", expected=422)
    rejected = post(expected=422, **{"unknown-field-marker": "private-input-marker"})
    assert set(rejected) == {"error"}
    assert "private-input-marker" not in rejected["error"] and "unknown-field-marker" not in rejected["error"]
    post(content="https://example.org 보류")
    rid = str(uuid.uuid4())
    with ThreadPoolExecutor(3) as pool:
        sends = list(pool.map(lambda _: post(content="가" * 100, request=rid, parent=13), range(3)))
    assert all(s == {"accepted": True} for s in sends)
    post(content="다른 문장", request=rid, parent=13, expected=409)
    q = check("GET", "/api/comments?status=pending")
    assert q["total"] == 2 and "가" * 100 not in check("GET", path).decode()
    assert sum(i["suspect"] for i in q["items"]) == 1
    for source in [path, path + "?amp=1", "/feed/", "/feed/atom/", "/comments/feed/", path + "feed/", "/comments/feed/atom/", path + "feed/atom/"]:
        assert "가" * 100 not in check("GET", source).decode()
    assert all(
        "가" * 100 not in msg["content"]
        for msg in check("GET", f"/api/reader/comments?article={FIRST}")["items"]
    )
    item = next(i for i in q["items"] if not i["suspect"])
    assert t.sql("SELECT count(*) FROM delivery_changes WHERE cause='comment'") == "0"
    yes = change(item, "approve")
    destinations = t.sql(f"""SELECT j.endpoint||' '||j.path FROM delivery_changes c
        JOIN delivery_intents i ON i.change_id=c.id JOIN delivery_jobs j ON j.id=i.job_id
        WHERE c.cause='comment' AND subject={int(item['id'])}""").splitlines()
    assert {"purge " + path, "purge " + path + "feed/atom/", "purge /comments/feed/",
            "purge " + path + "comment-page-2/"} <= set(destinations)
    assert all(j.startswith("purge ") for j in destinations)
    change(item, "approve", 409)
    assert "가" * 100 in check("GET", path).decode()
    spam = change(yes, "spam")
    assert "가" * 100 not in check("GET", path).decode()
    restored = change(spam, "restore")
    assert restored["status"] == "approved"
    trash = change(restored, "trash")
    assert trash["status"] == "trash"
    assert change(trash, "restore")["status"] == "approved"
    hidden = change(dict(id=13, version=1), "trash")
    assert 'id="comment-14"' not in check("GET", path).decode()
    steady = t.sql(epoch)
    assert apply(t, "comments.sql", rows) == 0
    assert t.sql(epoch) == steady
    assert 'id="comment-14"' not in check("GET", path).decode()
    change(hidden, "restore")
    assert 'id="comment-14"' in check("GET", path).decode()
    branch = change(dict(id=14, version=1), "spam")
    hidden = change(dict(id=13, version=3), "trash")
    change(hidden, "restore")
    for version in [path, path + "?amp=1"]:
        html = check("GET", version).decode()
        assert (
            'id="comment-13"' in html and 'id="comment-14"' not in html and 'id="comment-15"' not in html
        )
    check("GET", "/comments/15", status=404)
    change(branch, "restore")
    assert 'id="comment-15"' in check("GET", path + "?amp=1").decode()
    rows[0]["items"][0]["content"] = "수정된 원본"
    try:
        apply(t, "comments.sql", rows)
    except TransferError:
        pass
    else:
        raise AssertionError("A changed imported comment was silently accepted")
    assert t.sql("SELECT count(*) FROM comment_actions") == "11"
    print(
        "Discussion pagination, deep links, moderation, 300-byte limit, duplicates, replies and suppression OK"
    )


if __name__ == "__main__":
    run()
