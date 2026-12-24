"""Read-only confirmation of the second search pass. No references from the network."""

import json
import sys
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from publication import ARCHIVE
from search_reference import FIELDS, inventory
from target import Target


def expected_search(name, pair=None):
    file = ARCHIVE / ("search-reference-" + name + ".jsonl")
    target = Target(name)
    if not file.is_file():
        assert target.sql("SELECT count(*) FROM wp_search_reference;") == "0"
        return {}, {}
    actual = target.sql("""BEGIN READ ONLY;
      SELECT json_build_array(article_id,proof,defaults,needs_review,featured,picture_hash,
                              picture_path,picture_width,picture_height)
      FROM wp_search_reference ORDER BY article_id;
    ROLLBACK;""")
    db = {k: values for k, *values in map(json.loads, actual.splitlines())}
    assert db
    heads = inventory()
    lookup = {}
    records = list(map(json.loads, file.read_bytes().splitlines()))
    additional = {}
    if pair:
        from additions import capture

        _, packets, _, additional, _ = capture(pair)
        assert not additional.keys() & heads.keys()
        records.extend(p["reference"] for p in packets if "reference" in p)
    for row in records:
        i = row["article"]
        assert i not in lookup
        head = additional[i] if i in additional else heads[i]
        h = {k: head.get(k) for k in FIELDS}
        proof = sha256(json.dumps(h, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        assert proof == row["proof"]
        pic = row.get("picture") or {}
        assert db.pop(i) == [
            proof,
            row["defaults"],
            row["review"],
            *(pic.get(k) for k in ("featured", "key", "path", "width", "height")),
        ]
        lookup[i] = row
    assert not db
    return lookup, heads


def projected(post, records):
    row = records.get(post["id"])
    if not row:
        return post
    assert row["path"] == post["path"] and row["source"] == post["hash"]
    doc = {**post["doc"], **row["defaults"]}
    return dict(post, doc=doc, searchReview=post["searchReview"] or row["review"], social=row["picture"])


def check_original(post, tags, heads, breaks=None):
    if not heads:
        return
    source = heads[post["id"]]
    for field in (
        "canonical",
        "og:url",
        "shortlink",
        "og:image",
        "twitter:image",
        "title",
        "og:title",
        "twitter:title",
    ):
        assert source[field] == tags[field], field
    previous = [int(source["og:image:width"]), int(source["og:image:height"])]
    actual = [int(tags["og:image:width"]), int(tags["og:image:height"])]
    pic = post.get("social") or {}
    if "display" in pic:
        assert previous == pic["display"] and previous[0] == 1024
        assert actual == [pic["width"], pic["height"]] and actual[0] > previous[0]
        assert (2 * actual[1] * previous[0] + actual[0]) // (2 * actual[0]) == previous[1]
    else:
        assert previous == actual
    if source.get("amphtml") and tags.get("amphtml"):
        assert tags["amphtml"] == source["amphtml"]
    pair = (breaks or {}).get(post["id"])
    if post["searchReview"]:
        assert not pair and tags["description"] != source["description"]
    elif pair:
        assert not post["doc"]["seoDescription"] and not post["doc"]["excerpt"]
        assert pair == (source["description"], tags["description"])
    else:
        assert source["description"] == tags["description"]
