"""Synthetic asset collisions and exact historical addresses on an isolated DB only."""

from dataclasses import replace
from pathlib import Path
from urllib.parse import quote
import hashlib
import sys
import unicodedata
from xml.etree import ElementTree as XML
from http_check import png, check, req
from media_http import get, media_response

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from target import Target, TransferError
from ingest import Record, commit, stage, load_media, apply


def legacy_media(target, article_path):
    current = check("GET", "/api/media/783")
    payload = {key: current[key] for key in ("version", "caption", "description", "credit")}
    updated = check("PUT", "/api/media/783", dict(payload, alt="옛 사진 변경"))
    paths = target.sql(f"""SELECT j.path FROM delivery_jobs j JOIN delivery_intents i ON j.id=i.job_id
        JOIN delivery_changes c ON c.id=i.change_id WHERE c.cause='media' AND c.subject=783
        AND c.revision={int(updated['version'])} AND j.endpoint='purge'""").splitlines()
    assert article_path in paths and article_path + "?amp=1" in paths
    # The other published story removed this photo. Equal bytes are not shared metadata.
    assert "/car/evidence/" not in paths


def run():
    target = Target("disposable")
    a = png(128)
    b = png(129)

    def record(name, body, owner, kind="full", mime="image/png"):
        return Record.create(
            name, hashlib.sha256(body).hexdigest(), len(body), mime, [[owner, kind, 2, 1]]
        )

    old = record("2024/03/서울 +Blue.png", a, 782)
    copy = record("2025/01/Same-Mixed.PNG", a, 783)
    web = record("2025/01/smaller-2x1.png", b, 783, "large")
    aliases = [old, copy, web]
    blobs = {old.digest: a, web.digest: b}

    def data(r):
        return blobs[r.digest]

    assert stage(target, aliases, data) == 2
    assert commit(target, aliases) == 3
    assert stage(target, aliases, data) == 0
    assert commit(target, aliases) == 0
    assert target.sql("SELECT count(DISTINCT object_key) FROM wp_image_routes;") == "2"
    for path, body in [(old.path, a), (copy.path, a), (web.path, b)]:
        assert get(path)[0] == body and get(path + "?version=x")[0] == body
        media_response(path)
    for name in ["서울 +Blue.png", unicodedata.normalize("NFD", "서울 +Blue.png")]:
        url = "/wp-content/uploads/2024/03/" + quote(name)
        for variant in [url, url.replace("%EC", "%ec"), url.replace("%2B", "+")]:
            assert get(variant)[0] == a
    get(copy.path.lower(), 404)
    get("/wp-content/uploads/2024/03/" + quote(quote("서울 +Blue.png")), 404)
    for bad in ["%252e%252e/image.png", "foo%2Fbar.png", "missing.webp"]:
        get("/wp-content/uploads/2024/03/" + bad, 404)
    collision = record("2024/03/서울 +Blue.png", b, 782)
    stray = record("2025/01/should-not-appear.png", b, 783)
    stage(target, [stray, collision], data)
    try:
        commit(target, [stray, collision])
    except TransferError:
        pass
    else:
        raise AssertionError("A URL was reassigned")
    for invalid in [
        replace(old, size=old.size + 1),
        replace(old, action="review"),
        replace(old, owners=[[782, "full", 3, 1]]),
        replace(old, path=copy.path),
    ]:
        try:
            commit(target, [stray, invalid])
        except TransferError:
            pass
        else:
            raise AssertionError("Conflicting bytes, policy, dimensions or path accepted")
        get(stray.path, 404)
    assert get(old.path)[0] == a
    try:
        stage(target, [record("2025/01/corrupt.png", png(127), 786)], lambda _: a)
    except TransferError:
        pass
    else:
        raise AssertionError("bad data accepted")
    assets = [
        dict(
            id=i,
            path=r.path,
            thumb=r.path,
            width=2,
            height=1,
            alt="고유 대체문구 " + str(i),
            caption="가" * 9933 if i == 783 else "원문",
            credit="출처",
            description="",
            created="2024-05-01T00:00:00Z",
        )
        for i, r in ((782, old), (783, copy))
    ]
    assert load_media(target, assets) == 2
    assert load_media(target, assets) == 0
    one = check("GET", "/api/media/782")
    two = check("GET", "/api/media/783")
    assert one["url"] == old.path and two["url"] == copy.path and one["alt"] != two["alt"]
    check(
        "PUT",
        "/api/media/782",
        dict(version=1, alt="하나만 변경", caption="", description="", credit=""),
    )
    assert check("GET", "/api/media/783") == two
    assert load_media(target, assets) == 0 and check("GET", "/api/media/782")["alt"] == "하나만 변경"
    assert get(copy.path)[0] == a
    long_caption = {key: two[key] for key in ("caption", "credit", "description", "version")}
    assert len(long_caption["caption"]) == 9933
    saved = check("PUT", "/api/media/783", dict(long_caption, alt="별도 설명"))
    assert saved["caption"] == two["caption"]
    for field, limit in [("caption", 12000), ("alt", 2000)]:
        changed = dict(long_caption, alt="제한 확인", version=saved["version"])
        changed[field] = "가" * (limit + 1)
        check("PUT", "/api/media/783", changed, status=422)
    long_doc = {"blocks": [dict(kind="image", asset=783, caption=saved["caption"])]}
    kept = check("POST", "/api/articles", req(long_doc))
    assert kept["doc"]["blocks"][0]["caption"] == saved["caption"]
    assert load_media(target, assets) == 0 and check("GET", "/api/media/783") == saved
    print("Long legacy caption, independent metadata changes and editorial round trip OK")
    doc = dict(
        title="원 주소 그대로",
        category="car",
        author="검수팀",
        slug="historical-photo",
        featured=782,
        blocks=[
            dict(kind="image", asset=783, variant=web.path, alt="서울"),
            dict(kind="image", asset=782, alt="다른 컷"),
        ],
    )
    post = check("POST", "/api/articles", req(doc, "publish"))
    for suffix in ("", "?amp=1"):
        html = check("GET", post["livePath"] + suffix).decode()
        assert 'src="' + web.path + '"' in html and 'src="' + old.path + '"' in html
    # Import evidence for an independent test article, without a corresponding announcement.
    target.sql("""
        BEGIN;
        INSERT INTO articles(id,live_path,published_at)
          VALUES (840,'/car/evidence/',now()-interval '1 day');
        INSERT INTO versions(article_id,rev,doc,saved_at,action)
          VALUES (840,1,'{"category":"car","slug":"evidence","title":"기존 기사","author":"검수팀",
              "featured":782,"blocks":[{"kind":"image","asset":783}]}','2024-08-12T04:00:00Z','import');
        INSERT INTO paths(path,article_id,active) VALUES('/car/evidence/',840,true);
        INSERT INTO wp_imports(article_id,guid,source_digest) VALUES(840,'sample',repeat('c',64));
        UPDATE articles SET live=1,head=1 WHERE id=840;
        COMMIT;
    """)
    original = dict(
        id=840,
        path="/car/evidence/",
        modified="2024-08-12T04:00:00Z",
        digest="c" * 64,
        images=[copy.path, old.path, copy.path],
        keys=[copy.fingerprint, old.fingerprint, copy.fingerprint],
    )
    for invalid in [dict(original, keys=["b" * 64] * 3), dict(original, digest="a" * 64)]:
        try:
            apply(target, "sitemaps.sql", [invalid])
        except TransferError:
            pass
        else:
            raise AssertionError("Unverified XML import")
    assert apply(target, "sitemaps.sql", [original]) == 1
    assert apply(target, "sitemaps.sql", [original]) == 0

    def current():
        root = XML.fromstring(check("GET", "/post-sitemap1.xml"))
        origin = "https://econmingle.com"
        node = next(n for n in root if n.findtext("{*}loc") == origin + original["path"])
        return [img.findtext("{*}loc").removeprefix(origin) for img in node.findall("{*}image")]

    assert current() == original["images"]
    initial = check("GET", "/api/articles/840")
    revised = dict(initial["doc"], title="편집한 제목")
    saved = check("POST", "/api/articles", req(revised, "publish", initial))
    assert current() == original["images"]
    revised["blocks"] = [dict(kind="paragraph", html="교체한 문단")]
    check("POST", "/api/articles", req(revised, "publish", saved))
    assert current() == [old.path]
    legacy_media(target, post["livePath"])
    print("Sitemap import rejects mismatches and preserves original order until media changes OK")
    print(
        "Verified historical URLs, NFC/NFD, immutable bytes, separate owners, reimport and rollback OK"
    )


if __name__ == "__main__":
    run()
