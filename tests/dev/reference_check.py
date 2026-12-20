"""Regression for projected WordPress search fields, independent history and share images."""

import copy
import datetime as dt
import json
import os
import re
import time

from http_check import check, req
from import_check import Target, TransferError, apply, create, digest


def run():
    assert os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    target = Target("disposable")

    def sql(query):
        return target.sql(query)

    photo = sql("""SELECT r.path,r.path_hash,o.media_id FROM wp_image_routes r
      JOIN wp_image_owners o USING(path_hash) WHERE o.media_id=783 AND o.kind='full'""").split("|")
    wire, key = sql("""SELECT r.path,r.path_hash FROM wp_image_routes r
      JOIN wp_image_owners o USING(path_hash) WHERE o.media_id=783 AND o.kind='large'""").split("|")
    desc = "이번 공개 기사에서 확인한 두 번째 문단입니다."
    first, second, third = (create(n, photo) for n in (9100860, 9100861, 9100862))
    first["doc"]["blocks"][0]["html"] = desc
    first["source"][0] = "<p>" + desc + "</p>"
    first["doc"]["blocks"][0]["sourceKey"] = digest(str(first["id"]) + "/0/" + first["source"][0])
    first["hash"] = digest("".join(first["source"]))
    third["doc"]["seoDescription"] = "편집자가 직접\u00a0\n입력한 설명\u00a0"
    third["doc"]["seoTitle"] = "기사와 공유용 검색 제목\u00a0"
    assert apply(target, "articles.sql", [first, second, third]) == 3
    ident = first["id"]
    api = f"/api/articles/{ident}"
    history = check("GET", api + "/versions/1")
    stamp = f"""SELECT p.published_at,p.updated,a.changed_at,s.sort_time,s.updated
        FROM published p JOIN articles a USING(id) JOIN sitemap_entries s USING(id)
        WHERE p.id={ident}"""
    original = sql(stamp)
    assert original

    def public_dates():
        page = check("GET", first["path"]).decode()
        document = json.loads(
            re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)[1]
        )
        return document["datePublished"], document["dateModified"]

    dates = public_dates()
    pending = check("GET", second["path"]).decode()

    def record(p):
        return dict(
            article=p["id"],
            path=p["path"],
            source=p["hash"],
            proof=digest(p["path"]),
            defaults={},
            review=True,
            picture=None,
        )

    picture = dict(key=key, path=wire, wire=wire, width=2, height=1, featured=783)
    title = first["doc"]["title"] + " - 이콘밍글"
    safe = dict(
        record(first),
        review=False,
        defaults={"seoDescription": desc, "seoTitle": title},
        picture=picture,
    )
    flag = record(second)

    def load(rows):
        return apply(target, "search_reference.sql", rows)

    def reject(item):
        try:
            load([flag, item])
        except TransferError:
            return
        raise AssertionError("Invalid publication reference accepted")

    for changed in [
        dict(source="0" * 64),
        dict(path="/car/other/"),
        dict(defaults={"blocks": []}),
        dict(defaults={"seoDescription": "AI로 자동 요약된 문장 전부"}),
        dict(defaults={"seoDescription": "<script>bad script</script>"}),
        dict(review=True),
        dict(picture=dict(picture, width=99)),
        dict(picture=dict(picture, featured=782)),
        dict(picture=dict(picture, path=photo[0])),
        dict(picture=dict(picture, key="0" * 64)),
        dict(picture=dict(picture, wire="/wp-content/uploads/2024/09/unknown.png")),
    ]:
        reject(dict(safe, **changed))
    reject(dict(record(third), review=False, defaults={"seoDescription": desc}))
    assert sql("SELECT count(*) FROM wp_search_reference") == "0"
    assert load([safe]) == 1
    reject(dict(safe, proof="4" * 64))
    assert sql("SELECT count(*) FROM wp_search_reference") == "1"
    assert load([safe, flag]) == 1
    epoch = "SELECT epoch FROM reader_freshness"
    before = sql(epoch)
    assert load([safe, flag]) == 0 and sql(epoch) == before
    assert apply(target, "articles.sql", [first, second, third]) == 0
    assert sql(epoch) == before
    assert sql("SELECT search_review FROM review_candidates WHERE id=9100861") == "t"
    assert sql("SELECT count(*) FROM events WHERE article_id BETWEEN 9100860 AND 9100862") == "0"
    assert (
        sql("SELECT has_table_privilege('newsroom','wp_search_reference','INSERT,UPDATE,DELETE')") == "f"
    )
    assert check("GET", api + "/versions/1") == history
    assert sql(stamp) == original and public_dates() == dates
    assert check("GET", second["path"]).decode() == pending
    for variant in ("", "?amp=1"):
        body = check("GET", third["path"] + variant).decode()
        explicit = third["doc"]["seoTitle"]
        assert f"<title>{explicit}</title>" in body
        assert f'property="og:title" content="{explicit}"' in body
        assert f'name="twitter:title" content="{explicit}"' in body
        snippet = third["doc"]["seoDescription"].replace("\n", " ")
        for attr in ('name="description"', 'property="og:description"', 'name="twitter:description"'):
            assert f'{attr} content="{snippet}"' in body
        graph = json.loads(
            re.search(r'<script type="application/ld\+json">(.*?)</script>', body, re.S)[1]
        )
        assert graph["description"] == snippet
    post = check("GET", api)
    assert post["doc"]["seoDescription"] == desc and post["doc"]["seoTitle"] == title

    def verify(path, expected, image, structured=photo[0]):
        page = check("GET", path).decode()
        assert "<title>" + expected + "</title>" in page
        for attr in ('property="og:image"', 'name="twitter:image"'):
            assert f'{attr} content="https://econmingle.com{image}"' in page
        assert '"url":"https://econmingle.com' + structured + '"' in page
        assert 'property="og:image:width" content="2"' in page
        assert 'property="og:image:height" content="1"' in page

    verify(first["path"], title, wire)
    verify(first["path"] + "?amp=1", title, wire)
    edited = copy.deepcopy(post["doc"])
    edited.update(seoTitle="이후 편집본", seoDescription="편집부가 수정한 설명")
    draft = check("POST", "/api/articles", req(edited, "save", post))
    assert draft["doc"]["seoTitle"] == "이후 편집본" and draft["liveVersion"] == 1
    verify(first["path"], title, wire)
    verify(f"/preview/{ident}/", "이후 편집본", wire)
    live = check("POST", "/api/articles", req(edited, "publish", draft))
    assert live["liveVersion"] != 1
    verify(first["path"], "이후 편집본", wire)
    assert check("GET", api + "/versions/1") == history
    assert load([safe, flag]) == 0
    changed = dict(edited, featured=782)
    assert check("GET", api)["doc"]["seoDescription"] == edited["seoDescription"]
    later = (dt.datetime.now(dt.timezone(dt.timedelta(hours=9))) + dt.timedelta(days=2)).strftime(
        "%Y-%m-%dT%H:%M"
    )
    scheduled = check("POST", "/api/articles", req(changed, "schedule", live, later))
    assert (
        scheduled["liveVersion"] == live["liveVersion"]
        and scheduled["scheduledVersion"] != live["liveVersion"]
    )
    verify(first["path"], "이후 편집본", wire)
    verify(first["path"] + "?amp=1", "이후 편집본", wire)
    new = sql("SELECT path FROM media WHERE id=782")
    verify(f"/preview/{ident}/", "이후 편집본", new, new)
    sql(f"UPDATE articles SET due=now()-interval '1 minute' WHERE id={ident} AND planned IS NOT NULL")
    for _ in range(50):
        if check("GET", api)["liveVersion"] == scheduled["scheduledVersion"]:
            break
        time.sleep(0.25)
    else:
        raise AssertionError("Scheduled replacement not published")
    for suffix in ["", "?amp=1"]:
        verify(first["path"] + suffix, "이후 편집본", new, new)
    assert load([safe, flag]) == 0
    verify(first["path"], "이후 편집본", new, new)
    assert check("GET", api)["doc"]["seoDescription"] == edited["seoDescription"]
    print(
        "Unchanged SEO, sitemap and article timestamps. Scheduled preview and live share images switch independently OK"
    )
    print(
        "Preserved snippets and social thumbnails, stale reference rollback, original history, preview and later revisions OK"
    )


if __name__ == "__main__":
    run()
