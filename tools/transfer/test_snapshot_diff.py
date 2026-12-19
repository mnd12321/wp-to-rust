"""Only synthetic public post and comment ledgers. No server or source files."""

import gzip
import json
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from snapshot_diff import audit, compare, index, summarize
from target import TransferError

STAMP = "20250112T000001Z"


def item(key=1):
    return {
        "id": key,
        "slug": f"article-{key}",
        "guid": f"urn:post:{key}",
        "comments": 3,
        "title": "테스트 기사",
        "author": "표본 기자",
        "excerpt": "",
        "published": "2025-01-01T00:00:01Z",
        "modified": "2025-01-01T00:00:02Z",
        "sha": sha256(b"unmodified source").hexdigest(),
        "terms": [
            dict(id=9, kind="category", name="뉴스", slug="news"),
            dict(id=8, kind="post_tag", name="사회", slug="society"),
        ],
        "meta": {"rank_math_primary_category": "9"},
    }


def thread(key=1, n=3):
    return {"article": key, "total": n, "state": "open"}


class Difference(unittest.TestCase):
    def test_compare_uses_source_hash_not_cleaned_article(self):
        x = item()
        y = deepcopy(x)
        y["terms"].reverse()
        result = compare(index([x]), index([y]), [thread()])
        self.assertEqual(result, {})
        self.assertEqual(summarize(result), {"affected": 0, "differences": {}})

    def test_counts_one_affected_article_even_with_several_fields(self):
        x = item()
        y = {**deepcopy(x), "sha": "a" * 64, "comments": 4, "modified": "2025-01-02T00:00:02Z"}
        y["meta"]["rank_math_description"] = "신규 설명"
        y["terms"][0]["slug"] = "economy"
        d = compare(index([x, item(2)]), index([y, item(3)]), [thread(), thread(2)])
        self.assertEqual(
            d,
            {
                "added": [3],
                "absent": [2],
                "comments": [1],
                "terms": [1],
                "path": [1],
                "meta": [1],
                "sha": [1],
                "modified": [1],
            },
        )
        stats = summarize(d)
        self.assertEqual(stats["affected"], 3)
        self.assertEqual(stats["differences"], dict.fromkeys(d, 1))
        self.assertNotIn(y["meta"]["rank_math_description"], json.dumps(stats, ensure_ascii=False))

    def test_counts_are_checked_against_actual_import_ledger(self):
        x = index([item()])
        self.assertEqual(compare(x, x, [thread(n=2)]), {"comments": [1]})
        self.assertEqual(compare(x, index([{**item(), "comments": 2}]), [thread(n=2)]), {})
        for rows in ([], [thread(), thread()], [thread(2)], [thread(n=True)]):
            with self.assertRaises(TransferError):
                compare(x, x, rows)

    def test_incomplete_or_ambiguous_rows_fail_closed(self):
        x = item()
        for bad in [
            [],
            [x, x],
            [x, dict(x, id=2)],
            [dict(x, id=True)],
            [dict(x, comments=-1)],
            [dict(x, draft="private")],
            [dict(x, terms=x["terms"] * 2)],
            [dict(x, slug="../x")],
            [dict(x, sha="no")],
            [dict(x, modified="yesterday")],
            [dict(x, meta={"rank_math_primary_category": "8"})],
            [dict(x, meta={**x["meta"], "unknown": "field"})],
        ]:
            with self.assertRaises(TransferError):
                index(bad)

    def test_stamp_and_inputs_are_local_and_verified(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t).resolve()
            refreshed = root / "refreshed"
            refreshed.mkdir()
            with patch("publication.ARCHIVE", root), patch("snapshot_diff.ARCHIVE", root):

                def save(path, rows):
                    with gzip.open(path, "wt", encoding="utf-8") as out:
                        for row in rows:
                            print(json.dumps(row), file=out)

                save(root / "metadata.jsonl.gz", [item()])
                save(root / "confirmed-discussions.jsonl.gz", [thread(), thread(2)])
                new = refreshed / f"{STAMP}.jsonl.gz"
                save(new, [item(2), item()])
                delta = root / "published-delta.json"
                delta.write_text(json.dumps([dict(item(2), body="unmodified source")]))
                self.assertEqual(audit(STAMP), ({"baseline": 2, "current": 2, "comments": 6}, {}))
                for stamp in ("../" + STAMP, STAMP + ".jsonl.gz", "20250229T300000Z"):
                    with self.assertRaises(TransferError):
                        audit(stamp)
                delta.write_text(json.dumps([dict(item(2), body="tampered")]))
                with self.assertRaises(TransferError):
                    audit(STAMP)
                delta.write_text(json.dumps([dict(item(2), body="unmodified source")]))
                original = new.rename(root / "tmp.gz")
                new.symlink_to(original)
                with self.assertRaises(TransferError):
                    audit(STAMP)


if __name__ == "__main__":
    unittest.main()
