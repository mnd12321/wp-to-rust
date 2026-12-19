"""Private gallery evidence, markup and replay against synthetic posts only."""

import json
import os

from http_check import check
from import_check import Target, TransferError, apply, create, digest
from media_http import get

IDENT = 9100129


def main():
    assert os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    target = Target("disposable")
    media = target.sql("""SELECT r.path,r.path_hash,m.id FROM wp_image_routes r JOIN wp_image_owners o USING(path_hash)
      JOIN media m ON m.id=o.media_id WHERE o.kind='full' AND r.action='keep' AND o.width>0 AND o.height>0
      ORDER BY m.id LIMIT 1""").split("|")
    post = create(IDENT, media)
    url = "https://car.withnews.kr/wp-content/uploads/2025/01/fixture.jpg"
    source = f'<figure><img src="{url}"><figcaption>사진 &amp; 설명</figcaption></figure>'
    token = digest(f"{IDENT}/1/" + source)
    post["source"][1] = source
    post["doc"]["blocks"][1] = dict(kind="legacy", html=source, sourceKey=token)
    post["hash"] = digest("".join(post["source"]))
    post["hold"] = True
    assert apply(target, "articles.sql", [post]) == 1
    prior = json.loads(
        target.sql("""SELECT jsonb_agg(jsonb_build_object('article',article_id,
       'number',ordinal,'token',token,'reason',reason,'stated',stated,'actual',actual,'url',url))
       FROM wp_review_issues""")
    )
    issue = dict(article=IDENT, number=2, token=token, reason="external", url=url)
    assert apply(target, "review.sql", [*prior, issue]) == 1

    def review():
        [item] = check("GET", f"/api/review?q={IDENT}")["items"]
        return item

    first = review()
    assert not first["ready"] and not first["photos"]
    photo = dict(
        type="photo",
        original=url,
        src=url,
        width=600,
        height=400,
        caption="사진 & 설명",
        alt="자료 사진",
        observed="2026-12-01T00:00:00Z",
    )
    valid = dict(article=IDENT, number=2, token=token, parts=[photo])

    def reject(row):
        try:
            apply(target, "figures.sql", [row])
        except TransferError:
            return
        raise AssertionError("Unexpected figure accepted")

    for wrong in (
        dict(src=url + "a"),
        dict(width=0),
        dict(original=url + "a", src=url + "a"),
        dict(observed=None),
        dict(target="0" * 64),
    ):
        reject(dict(valid, parts=[{**photo, **wrong}]))
    reject(dict(valid, parts=[dict(type="text", body="누락")]))
    reject(dict(valid, number=1))
    assert not review()["ready"]
    assert apply(target, "figures.sql", [valid]) == 1
    assert apply(target, "figures.sql", [valid]) == 0
    reject(dict(valid, parts=[dict(photo, caption="일치하지 않음")]))
    item = review()
    assert item["ready"] and not item["checked"] and item["evidence"] != first["evidence"]
    [record] = item["photos"]["2"]
    assert not record["recovered"] and record["width"] == 600 and record["observed"] == photo["observed"]
    for suffix in ("", "?amp=1"):
        body = get(post["path"] + suffix)[0].decode()
        assert f'href="{url}"' in body and f'src="{url}"' not in body
        assert 'rel="noopener noreferrer"' in body and "사진 &amp; 설명" in body
    print("Original caption, private external link, manifest conflicts and inspection readiness OK")


if __name__ == "__main__":
    main()
