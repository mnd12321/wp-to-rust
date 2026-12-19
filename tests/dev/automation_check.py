"""WordPress-compatible drafts in the throwaway app only. No vendor or production calls."""

import hashlib
import os
import secrets
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

from http_check import BASE, HEADERS, check, png, req

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from ingest import apply
from target import Target


def ident():
    return str(uuid.uuid4())


prefix = "/wp-json/wp/v2/"
media_path = "media?" + urlencode(
    dict(title="사진", alt_text="기자 사진", caption="현장 모습", description="사진 제공")
)
draft = dict(
    title="전환 점검",
    slug="test-draft",
    content="<!-- wp:paragraph --><p>기사 <b>초안</b>입니다.</p><!-- /wp:paragraph -->",
    categories=[314],
    tags=[812],
    status="draft",
    meta=dict(rank_math_description="공개 전 설명"),
)
auth = {}
target = None


def send(route, payload, expected=200, job=None, role="text", **params):
    headers = {"Authorization": "Bearer " + auth[role]} if role else {}
    if job:
        headers["X-Econ-Job"] = job
    headers.update(params)
    return check("POST", prefix + route, payload, expected, headers)


def start(job, number=1, expected=201, data=None, role="text"):
    return send(
        "posts", draft if data is None else data, expected, job, role, **{"X-Econ-Photos": str(number)}
    )


def photo(job, color, pos=1, expected=201, boundary=None, filename="기자-사진.png", role="picture"):
    headers = {"X-Econ-Position": str(pos)}
    b = png(color)
    if boundary:
        headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
        b = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: image/png\r\n\r\n'.encode()
            + b
            + f"\r\n--{boundary}--\r\n".encode()
        )
    else:
        headers["Content-Type"] = "image/png"
        headers["Content-Disposition"] = 'attachment; filename="' + quote(filename, safe="") + '"'
    return send(media_path, b, expected, job, role, **headers)


def story(pictures):
    return "<h2>사진 원고</h2><p>작업 완료</p>" + "".join(
        f'<!-- wp:image {{"id":{a["id"]}}} --><figure class="wp-block-image"><img class="wp-image-{a["id"]}" src="{a["source_url"]}" alt="현장"/><figcaption>취재 자료</figcaption></figure><!-- /wp:image -->'
        for a in pictures
    )


def finish(job, row, images, expected=200, body=None, version=1):
    return send(
        "posts/" + str(row["id"]),
        body if body is not None else dict(featured_media=images[0]["id"], content=story(images)),
        expected,
        job,
        "picture",
        **{"X-Econ-Base": str(version)},
    )


def item(row):
    return check("GET", "/api/articles/" + str(row["id"]))


def detail(row):
    return check("GET", "/api/automation/" + str(row["id"]))


def select(row, decision, code=200, state=None):
    info = detail(row) if state is None else state
    return check(
        "POST",
        "/api/automation/" + str(row["id"]),
        dict(action=decision, serial=info["serial"], base=info["version"]),
        code,
    )


def prepare():
    global target
    assert (
        __debug__
        and os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
        and BASE == "http://127.0.0.1:4281"
    )
    target = Target("disposable")
    send("tags", {"name": "지역"}, 401, role=None)
    auth["missing"] = secrets.token_hex(32)
    send("tags", {"name": "지역"}, 401, role="missing")
    target.sql("""
      INSERT INTO reader_tags(slug,name) VALUES('test-finance','재정') ON CONFLICT DO NOTHING;
    """)
    terms = [
        dict(id=314, kind="category", name="경제", slug="economy"),
        dict(id=812, kind="post_tag", name="재정", slug="test-finance"),
    ]
    assert apply(target, "terms.sql", terms) in (0, 2)
    assert apply(target, "terms.sql", terms) == 0
    primary = ident()
    for role, kind, source in [
        ("text", "draft", primary),
        ("picture", "photo", primary),
        ("other", "photo", ident()),
    ]:
        raw = secrets.token_hex(32)
        auth[role] = raw
        digest = hashlib.sha256(raw.encode()).hexdigest()
        target.sql(f"""
        INSERT INTO automation_sources(id,byline,origin) VALUES('{source}','경제부','{BASE}') ON CONFLICT DO NOTHING;
        INSERT INTO automation_keys(digest,source_id,ability,expires) VALUES('{digest}','{source}','{kind}',now()+interval '2 hours');
        """)


def contract():
    check("POST", "/api/articles", req({}), 403, {**HEADERS, "Authorization": "Bearer " + auth["text"]})
    send("tags", {"name": "거절"}, 403, **{"Origin": BASE})
    send("tags", {"name": "거절"}, 403, role="picture")
    duplicate = send("tags", {"name": "재정"}, 400)
    assert duplicate["code"] == "term_exists" and duplicate["data"]["term_id"] == 812
    tag = "새 태그 " + ident()[:8]
    t = send("tags", dict(name=tag), 201)
    assert t["id"] >= 200000000 and send("tags", dict(name=tag), 400)["data"]["term_id"] == t["id"]
    for name in ("publish", "future", "private"):
        start(ident(), 1, 400, dict(draft, status=name))
    start(ident(), 0, 403, role="picture")
    start(None, 0, 400)
    start(ident(), 1, 400, dict(draft, author=1))
    start(ident(), 0, 422, dict(draft, content='<div class="ai-summary-box">삭제</div>'))
    start(ident(), 0, 422, dict(draft, content="<script>no()</script>"))
    start(ident(), 0, 422, dict(draft, categories=[812]))
    start(ident(), 0, 422, dict(draft, tags=[314]))
    key = ident()
    new = dict(draft, tags=[812, t["id"]], categories=[])
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda _: start(key, 0, data=new), range(5)))
    row = rows[0]
    assert all(k == row for k in rows)
    assert row["id"] >= 200000000 and row["link"].startswith(BASE + "/")
    assert row["guid"]["rendered"] == BASE + "/?p=" + str(row["id"])
    assert row["title"]["raw"] == new["title"] and row["status"] == "draft"
    start(key, 0, 409, dict(new, title="다른 내용"))
    start(key, 1, 409, new)
    assert detail(row)["state"] == "ready" and item(row)["doc"]["tags"] == ["재정", tag]
    photo(key, 111, expected=409)
    assert item(row)["doc"]["category"] == "uncategorized"
    print(
        "Authentication separation, scoped roles, tags, no-photo drafts and concurrent retries OK",
        flush=True,
    )


def attachments():
    key = ident()
    row = start(key, 6)
    initial = item(row)
    assert initial["doc"]["seoDescription"] == "공개 전 설명"
    check("POST", "/api/articles", req(initial["doc"], "publish", initial), 409)
    photo(key, 1, expected=404, role="other")
    photo(key, 1, expected=403, role="text")
    photo(key, 1, expected=422, filename="not-an-image.jpg")
    photo(key, 1, expected=422, filename="../bad.png")
    photo(key, 1, 7, 409)
    first = photo(key, 121)
    assert first == photo(key, 121, boundary="different1") == photo(key, 121, boundary="next2")
    assert (
        first["source_url"].startswith(BASE + "/wp-content/uploads/")
        and first["source_url"] == first["guid"]["rendered"]
    )
    photo(key, 122, 1, 409)
    finish(key, row, [first], 409)
    assert detail(row)["uploaded"] == 1
    imgs = [first] + [photo(key, 120 + n, n) for n in range(2, 7)]
    finish(key, row, imgs, 409, version=2)
    finish(key, row, imgs, 422, dict(featured_media=1, content=story(imgs)))
    finish(key, row, imgs, 422, dict(featured_media=first["id"], content="<p> </p>"))
    finish(
        key,
        row,
        imgs,
        422,
        dict(featured_media=first["id"], content=story(imgs).replace(BASE, "https://else.invalid")),
    )
    finish(key, row, imgs, 400, dict(status="publish", content=story(imgs)))
    result = finish(key, row, imgs)
    assert finish(key, row, imgs) == result and result["version"] == 2
    assert detail(row)["state"] == "ready"
    doc = item(row)["doc"]
    assert all(
        doc[k] == initial["doc"][k]
        for k in ("author", "seoDescription", "title", "slug", "tags", "categories")
    )
    assert doc["featured"] == first["id"] and len(doc["blocks"]) == 8
    assert doc["blocks"][2]["alt"] == "현장" and doc["blocks"][2]["caption"] == "취재 자료"
    assert doc["blocks"][1]["html"] == "작업 완료"
    finish(
        key,
        row,
        imgs,
        409,
        dict(content=story(imgs).replace("작업 완료", "다시"), featured_media=first["id"]),
    )
    assert item(row)["status"] == "draft"
    print(
        "Six attachments, normalized binary and multipart replay, partial failure and synchronization OK",
        flush=True,
    )


def revised(row, n):
    current = item(row)
    current["doc"]["title"] = f"직접 편집한 원고 {n}"
    current["doc"]["blocks"][0]["html"] = f"<b>직접 고친 문단 {n}</b>"
    current["doc"]["seoDescription"] = f"편집자 설명 {n}"
    return check("POST", "/api/articles", req(current["doc"], "save", current))


def late_results():
    # Exercise real transactions, IDs and file installs. Every recovery must
    # preserve the editor's text, representative photo and public version.
    key = ident()
    row = start(key, 2)
    info = detail(row)
    pic = photo(key, 152)
    select(row, "manual", 409, info)
    scheduled = req(item(row)["doc"], "schedule", item(row), "2099-06-12T20:30")
    check("POST", "/api/articles", scheduled, 409)
    assert select(row, "manual")["state"] == "manual"
    # Simulate explicit manual completion and a published revision before the callback.
    current = item(row)
    current["doc"].update(title="수동 처리", featured=pic["id"], slug="manual-" + key)
    live = check("POST", "/api/articles", req(current["doc"], "publish", current))
    late = photo(key, 153, 2)
    assert finish(key, row, [pic, late], 202)["result"] == "proposal"
    assert item(row) == live
    assert select(row, "append")["state"] == "merged"
    after = item(row)
    assert after["liveVersion"] == live["version"] and after["version"] == live["version"] + 1
    assert after["doc"]["title"] == live["doc"]["title"] and after["doc"]["featured"] == pic["id"]
    check("POST", "/api/articles", req(after["doc"], "unpublish", after))
    for n in range(50):
        key = ident()
        row = start(key)
        current = revised(row, n)
        p = photo(key, 154)
        finish(key, {"id": row["id"] + 100000}, [p], 404)
        with ThreadPoolExecutor(2) as pool:
            answers = list(pool.map(lambda _: finish(key, row, [p], 202), range(2)))
        assert answers[0] == answers[1] and answers[0]["result"] == "proposal"
        original = item(row)
        assert original == current and original["version"] == 2
        proposal = detail(row)
        assert sum(x["action"] == "proposed" for x in proposal["history"]) == 1
        assert proposal["proposal"]["featured"] == p["id"]
        if n == 0:
            current = revised(row, "한 번 더")
            select(row, "append", 409, proposal)
            proposal = detail(row)
        if n < 2:
            continue
        action = "keep" if n % 2 == 0 else "append"
        selected = select(row, action, state=proposal)
        select(row, action, 409, proposal)
        assert finish(key, row, [p], 202) == answers[0]
        after = item(row)
        before = current["doc"]
        changed = after["doc"]
        if action == "keep":
            assert selected["state"] == "kept" and after == current
        else:
            assert selected["state"] == "merged" and after["version"] == current["version"] + 1
            assert changed["blocks"][:-1] == before["blocks"]
            assert changed["blocks"][-1]["asset"] == changed["featured"] == p["id"]
            assert all(changed[k] == v for k, v in before.items() if k not in ["blocks", "featured"])
    assert check("GET", "/api/automation?state=proposal")["total"] >= 2
    print(
        "50 editor interventions, delayed media, concurrent identical callbacks, decisions and live isolation OK",
        flush=True,
    )


def service_lifecycle():
    digest = hashlib.sha256(auth["text"].encode()).hexdigest()
    key = ident()
    row = start(key)
    target.sql(
        f"UPDATE automation_sources SET paused=true WHERE id=(SELECT source_id FROM automation_keys WHERE digest='{digest}')"
    )
    start(key, expected=503)
    target.sql(
        f"UPDATE automation_sources SET paused=false WHERE id=(SELECT source_id FROM automation_keys WHERE digest='{digest}')"
    )
    assert start(key) == row
    target.sql(f"UPDATE automation_keys SET disabled=true WHERE digest='{digest}'")
    start(key, expected=401)
    target.sql("UPDATE automation_keys SET expires=now()-interval '1 day'")
    photo(key, 156, expected=401)
    assert target.sql("SELECT has_table_privilege('newsroom','automation_keys','SELECT')") == "f"
    print(
        "Paused workflows, revoked and expired service credentials and replay permissions OK", flush=True
    )


def main():
    prepare()
    contract()
    attachments()
    late_results()
    service_lifecycle()


if __name__ == "__main__":
    main()
