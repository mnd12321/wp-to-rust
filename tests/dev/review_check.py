"""Exercise the editorial rehearsal queue with synthetic imports, without contacting any origin."""

import os
from concurrent.futures import ThreadPoolExecutor

from http_check import check, req
from import_check import Target, TransferError, apply, create, digest

FIRST = 9100120


def main():
    assert os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    target = Target("disposable")
    media = target.sql("""SELECT r.path,r.path_hash,m.id FROM wp_image_routes r JOIN wp_image_owners o USING(path_hash)
      JOIN media m ON m.id=o.media_id WHERE o.kind='full' AND r.action='keep' AND o.width>0 AND o.height>0
      ORDER BY m.id LIMIT 1""").split("|")
    row, other = (create(i, media) for i in (FIRST, FIRST + 1))
    row["source"][1] = '<img src="https://econmingle.com' + media[0] + '">'
    row["doc"]["blocks"][1]["sourceKey"] = digest(str(FIRST) + "/1/" + row["source"][1])
    row["hash"] = digest("".join(row["source"]))
    row["hold"] = True
    other["searchReview"] = True
    assert apply(target, "articles.sql", [row, other]) == 2
    assert apply(target, "articles.sql", [row, other]) == 0
    path = "/api/review"

    def queue(q=""):
        return check("GET", path + q)

    def item(q=""):
        return next(r for r in queue(q)["items"] if r["id"] == FIRST)

    def decision(r, action="verify"):
        return dict(
            live=r["live"],
            evidence=r["evidence"],
            serial=r["serial"],
            action=action,
            choices=["keep"] if action == "verify" else [],
        )

    def save(d, status=200):
        return check("POST", path + "/" + str(FIRST), d, status=status)

    assert queue()["total"] == 2
    assert queue("?kind=search")["items"][0]["description"] == "기존 글"
    assert not item()["ready"]
    save(decision(item()), status=409)
    issue = dict(
        article=FIRST,
        number=2,
        token=row["doc"]["blocks"][1]["sourceKey"],
        reason="id-conflict",
        stated=4,
        actual=int(media[-1]),
        url="https://econmingle.com" + media[0],
    )
    assert apply(target, "review.sql", [issue]) == 1
    assert apply(target, "review.sql", [issue]) == 0
    for wrong in [dict(issue, stated=33), dict(issue, number=1), dict(issue, article=FIRST + 1)]:
        try:
            apply(target, "review.sql", [wrong])
        except TransferError:
            continue
        raise AssertionError("Inconsistent review manifest accepted")
    a = item()
    assert a["ready"] and a["issues"][0]["number"] == 2
    assert queue("?kind=content")["total"] == 1
    assert queue("?q=9100120")["total"] == 1
    assert "doc" not in a and not a["checked"]
    before = target.sql(f"SELECT count(*) FROM events WHERE article_id={FIRST}")
    for wrong in [dict(live=9), dict(serial=2), dict(evidence="1" * 64)]:
        save({**decision(a), **wrong}, 409)
    for choices in [[], ["unknown"], ["keep", "keep"]]:
        save(dict(decision(a), choices=choices), 422)
    check("POST", path + "/" + str(FIRST), decision(a), status=403, headers={})

    def concurrent(_):
        try:
            save(decision(a))
            return 1
        except AssertionError as error:
            if "409" not in str(error):
                raise
            return 0

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(concurrent, range(2))) == 1
    b = item("?status=checked")
    assert b["checked"] and b["serial"] == 1 and b["choices"] == ["keep"]
    assert queue()["total"] == 1
    save(decision(b, "reopen"))
    save(decision(item()))
    assert target.sql(f"SELECT count(*) FROM events WHERE article_id={FIRST}") == before
    post = check("GET", f"/api/articles/{FIRST}")
    doc = dict(post["doc"], title="인터뷰 검수 수정", seoDescription="검토할 문구")
    draft = check("POST", "/api/articles", req(doc, "save", post))
    prior = item("?status=checked")
    assert prior["title"] != doc["title"] and prior["live"] == 1 and prior["head"] == 2
    check("POST", "/api/articles", req(doc, "publish", draft))
    save(decision(prior, "reopen"), 409)
    changed = item()
    assert changed["live"] == 3 and changed["description"] == "검토할 문구"
    assert not changed["checked"] and changed["evidence"] != a["evidence"]
    target.sql(f"UPDATE media SET version=version+1 WHERE id={int(media[-1])}")
    save(decision(changed), 409)
    changed = item()
    save(decision(changed))
    assert apply(target, "review.sql", [issue]) == 0
    assert item("?status=checked")["checked"]
    assert target.sql(f"SELECT count(*) FROM review_actions WHERE article_id={FIRST}") == "4"
    assert (
        target.sql(
            "SELECT has_table_privilege('newsroom','review_actions','UPDATE') OR has_table_privilege('newsroom','review_actions','DELETE')"
        )
        == "f"
    )
    print(
        "Import inspection, review and reopen, live revision, media drift, read-only drafts and concurrent decisions OK"
    )


if __name__ == "__main__":
    main()
