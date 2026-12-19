"""Crash, conflict and concurrent-edit checks in an isolated Compose project only."""

import copy
import datetime as dt
import json
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from http_check import check, req

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from ingest import apply
from target import Target, TransferError

FIRST = 9100021
ORIGIN = "https://econmingle.com"


def digest(s):
    return sha256(s.encode()).hexdigest()


def create(ident, r):
    title = "모의 이관 " + str(ident)
    slug = "staging-" + str(ident)
    path, ref, asset = r
    source = ["<p>기존 글</p>", '<img src="' + path + '">']
    blocks = [
        {"kind": "paragraph", "html": "기존 글"},
        {"kind": "image", "variant": path, "asset": int(asset)},
    ]
    for j, item in enumerate(blocks):
        item["sourceKey"] = digest(f"{ident}/{j}/" + source[j])
    return {
        "id": ident,
        "guid": f"{ORIGIN}/?p={ident}",
        "path": f"/car/{slug}/",
        "hash": digest("".join(source)),
        "source": source,
        "published": "2024-01-01T00:00:00Z",
        "modified": "2024-01-02T01:01:01Z",
        "images": [path],
        "keys": [ref],
        "hold": False,
        "searchReview": False,
        "doc": {
            "title": title,
            "slug": slug,
            "author": "이관 시험팀",
            "category": "car",
            "featured": int(asset),
            "blocks": blocks,
            "tags": ["이관 테스트"],
        },
    }


def reject(t, rows):
    try:
        apply(t, "articles.sql", rows)
    except TransferError:
        return
    raise AssertionError("Unexpected insert or silent overwrite")


def interruptions(t, rows):
    # End the database connection at a deterministic selection of statement
    # boundaries, including after the index trigger and just before COMMIT.
    text = (BASE / "tools/transfer/articles.sql").read_text()
    body = "\n".join(json.dumps(r, ensure_ascii=False).encode().hex() for r in rows)
    script = text.replace("__ROWS__", body)
    assert script.count("COMMIT;") == 1 and not os.environ.get("ECON_RELEASE_MODE")
    until = script.split("COMMIT;")[0]
    points = [
        until.index(part)
        for part in [
            "INSERT INTO versions(",
            "INSERT INTO paths(",
            "INSERT INTO wp_imports(",
            "INSERT INTO wp_blocks(",
            "CREATE TEMP TABLE notes ",
            "INSERT INTO wp_reconciliation(",
            "INSERT INTO wp_sitemap_images(",
            "UPDATE articles a SET",
            "DO $$BEGIN\n IF EXISTS(SELECT * FROM notes",
        ]
    ] + [len(until)]
    rng = random.Random(20261219)
    for cut in points + rng.choices(points, k=10):
        t.sql(until[:cut] + "\n\\q\n")
        assert t.sql(f"SELECT count(*) FROM articles WHERE id IN ({FIRST},{FIRST + 1})") == "0"


def main():
    assert os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    t = Target("disposable")
    t.sql("""
      INSERT INTO reader_authors(path,byline) VALUES ('/author/mock-review/','이관 시험팀');
      INSERT INTO reader_tags(slug,name) VALUES ('mock-transfer','이관 테스트');
    """)
    row = t.sql("""SELECT r.path,r.path_hash,m.id FROM wp_image_routes r JOIN wp_image_owners o USING(path_hash)
      JOIN media m ON m.id=o.media_id WHERE o.kind='full' AND r.action='keep' AND o.width>0 AND o.height>0
      ORDER BY m.id LIMIT 1""").split("|")
    first, second = (create(i, row) for i in (FIRST, FIRST + 1))
    if "--interruptions" in sys.argv:
        interruptions(t, [first, second])
        print("20 interrupted import transactions left zero articles")
    epoch = "SELECT epoch FROM reader_freshness"
    before = int(t.sql(epoch))
    assert apply(t, "articles.sql", [first]) == 1
    assert int(t.sql(epoch)) > before
    prior = check("GET", f"/api/articles/{FIRST}")
    existing = check("GET", f"/api/articles/{FIRST}/versions/1")
    invalid = copy.deepcopy(first)
    invalid["doc"]["title"] = "변경된 문서"
    reject(t, [invalid, second])
    invalid = copy.deepcopy(first)
    invalid["source"][0] = "다른 원문"
    reject(t, [invalid, second])
    invalid = copy.deepcopy(second)
    invalid["keys"] = ["1" * 64]
    reject(t, [invalid])
    invalid = copy.deepcopy(second)
    invalid["doc"]["blocks"][1]["asset"] = 191919191
    reject(t, [invalid])
    assert t.sql(f"SELECT count(*) FROM articles WHERE id={FIRST + 1}") == "0"
    assert check("GET", f"/api/articles/{FIRST}") == prior
    assert t.sql(f"SELECT count(*) FROM events WHERE article_id={FIRST}") == "0"

    def editor():
        post = prior
        later = (dt.datetime.now(dt.timezone(dt.timedelta(hours=9))) + dt.timedelta(days=2)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        for n, action in enumerate(["save", "schedule", "save", "cancel", "save", "schedule", "save"]):
            doc = dict(post["doc"], title=f"보존할 편집 이력 {n}")
            if n >= 5:
                doc["slug"] = "reserved-slug"
            post = check(
                "POST", "/api/articles", req(doc, action, post, later if action == "schedule" else "")
            )
        return post

    def insert():
        return sum(apply(t, "articles.sql", [first, second]) for _ in range(3))

    with ThreadPoolExecutor(3) as pool:
        editing = pool.submit(editor)
        writers = [pool.submit(insert) for _ in range(2)]
        assert sum(p.result() for p in writers) == 1
        current = editing.result()
    assert current == check("GET", f"/api/articles/{FIRST}")
    assert current["version"] == 8 and current["liveVersion"] == 1 and current["scheduledVersion"] == 7
    assert existing == check("GET", f"/api/articles/{FIRST}/versions/1")
    assert (
        t.sql(f"SELECT count(*) FROM events WHERE article_id IN ({FIRST},{FIRST + 1}) AND rev=1") == "0"
    )
    public = check("GET", first["path"]).decode()
    assert first["doc"]["title"] in public and "보존할 편집 이력" not in public
    stable = t.sql(epoch)
    assert apply(t, "articles.sql", [first, second]) == 0
    assert t.sql(epoch) == stable
    link = dict(id=FIRST, path="/car/an-old-title/", canonical=first["path"])
    assert apply(t, "aliases.sql", [link]) == 1
    assert apply(t, "aliases.sql", [link]) == 0
    assert (
        check("GET", link["path"] + "amp/?utm_source=wire", status=301)
        == first["path"] + "?amp=1&utm_source=wire"
    )
    for invalid in [
        dict(link, path=second["path"]),
        dict(link, path="/car/reserved-slug/"),
        dict(id=FIRST + 1, path="/car/reserved-slug/", canonical=second["path"]),
        dict(link, path="/car/../"),
        dict(link, path=first["path"].replace("/car/", "/economy/")),
        dict(link, path="/car/old/", canonical=second["path"]),
    ]:
        try:
            apply(t, "aliases.sql", [dict(link, path="/car/unchanged/"), invalid])
        except TransferError:
            pass
        else:
            raise AssertionError("Conflicting alias accepted")
        check("GET", "/car/unchanged/", status=404)
        check("GET", "/car/reserved-slug/", status=404)
    print(
        "Concurrent import, verified aliases, edited and scheduled revisions, abort on mismatch and no dispatch OK"
    )


if __name__ == "__main__":
    main()
