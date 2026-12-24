"""Use invented names and dates. No stored discussion or HTTP."""

import sys
import unittest
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as XML

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import TransferError
from verify_comments import extend_threads, rss_record


class VerifyMoreComments(unittest.TestCase):
    def test_count_open_identity_and_stability(self):
        source = [{"article": 21, "total": 1, "open": False, "items": [{"id": 13, "parent": 0}]}]
        row = dict(article=21, id=14, expected=1, accepting=False, parent=0)
        old = deepcopy(source)
        merged = extend_threads(source, [row, dict(row, id=16)])
        self.assertEqual(merged[0]["total"], 3)
        self.assertEqual([i["id"] for i in merged[0]["items"]], [13, 14, 16])
        self.assertEqual(source, old)
        for extra in (
            [dict(row, article=25)],
            [dict(row, id=13)],
            [row, row],
            [dict(row, parent=12)],
            [dict(row, expected=0)],
            [dict(row, accepting=True)],
        ):
            with self.assertRaises(TransferError):
                extend_threads(source, extra)
        self.assertEqual(source, old)

    def test_nested_replies_are_by_article_with_a_three_level_limit(self):
        source = [
            {"article": 21, "total": 1, "open": True, "items": [{"id": 13, "parent": 0}]},
            {"article": 22, "total": 1, "open": True, "items": [{"id": 8, "parent": 0}]},
        ]
        reply = dict(article=21, id=14, expected=1, accepting=True, parent=13)
        child = dict(reply, id=15, parent=14)
        result = extend_threads(source, [child, reply])
        self.assertEqual([x["total"] for x in result], [3, 1])
        self.assertEqual(
            {(x["id"], x["parent"]) for x in result[0]["items"]}, {(13, 0), (14, 13), (15, 14)}
        )
        for extra in (
            [child],
            [dict(reply, parent=8)],
            [reply, child, dict(reply, id=16, parent=15)],
            [dict(reply, parent=14)],
            [dict(reply, parent=16), dict(reply, id=16, parent=0)],
        ):
            with self.assertRaises(TransferError):
                extend_threads(source, extra)
        self.assertEqual(len(source[0]["items"]), 1)

    def test_delivery_stamp_and_every_field(self):
        item = XML.fromstring(
            "<item><link>/a/</link><guid>14</guid><creator>기자</creator>"
            "<pubDate>Fri, 10 Jul 2026 09:00:00 +0900</pubDate><title>소식</title></item>"
        )
        proof = rss_record(item)
        self.assertEqual(len(proof), 5)
        self.assertTrue(all(len(d) == 64 for d in proof))
        item.find("pubDate").text = "Fri, 10 Jul 2026 00:00:00 +0000"
        self.assertEqual(proof, rss_record(item))
        for key in ("link", "guid", "creator", "title"):
            changed = deepcopy(item)
            changed.find(key).text += "가"
            self.assertNotEqual(proof, rss_record(changed))
        item.find("pubDate").text = "Fri, 10 Jul 2026 00:00:01 +0000"
        self.assertNotEqual(proof, rss_record(item))


if __name__ == "__main__":
    unittest.main()
