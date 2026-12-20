"""Synthetic approved thread snapshots. Never connects to a database."""

import gzip
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from discussion_diff import audit, compare, fingerprint, ledger
from target import TransferError


def post(i=7, n=1):
    return dict(article=i, state="open", total=n)


def reply(i=1):
    return dict(
        id=i,
        article=7,
        parent=0,
        author="가:나",
        content="공개된 의견",
        published="2025-03-14T08:17:21Z",
    )


class DiscussionDiff(unittest.TestCase):
    def test_fingerprint_uses_utf8_length_and_original_parent(self):
        comment = reply()
        self.assertEqual(
            fingerprint(comment),
            sha256("1:7:0:2025-03-14T08:17:21Z:7:가:나공개된 의견".encode()).hexdigest(),
        )
        original = ledger([post()], [comment])
        for changed in (
            dict(comment, parent=2),
            dict(comment, author="가", content=":나공개된 의견"),
            dict(comment, published="2025-03-14T08:17:23Z"),
            dict(comment, content="본문 교체"),
        ):
            self.assertNotEqual(fingerprint(comment), fingerprint(changed))
            self.assertEqual(compare(original, ledger([post()], [changed])), {"changed": 1})

    def test_equal_totals_can_hide_replacements_or_thread_closures(self):
        first = ledger([post(), post(8, 0)], [reply()])
        second = ledger([dict(post(), state="closed"), post(9, 0)], [reply(2)])
        self.assertEqual(compare(first, first), {})
        self.assertEqual(
            compare(first, second),
            {"added": 1, "absent": 1, "openedOrClosed": 1, "newThreads": 1, "absentThreads": 1},
        )
        moved = ledger([post(n=0), post(8)], [dict(reply(), article=8)])
        self.assertEqual(compare(first, moved), {"changed": 1, "threadCounts": 2})

    def test_bad_types_extra_data_and_inconsistent_exports_are_rejected(self):
        for threads, comments in [
            ([], []),
            ([post(), post()], [reply()]),
            ([post()], []),
            ([post(n=2)], [reply(), reply()]),
            ([post()], [dict(reply(), article=9)]),
            ([post(n=True)], [reply()]),
            ([dict(post(), state="unknown")], [reply()]),
            ([post()], [dict(reply(), public=False)]),
            ([post()], [dict(reply(), id=True)]),
            ([post()], [dict(reply(), parent=-1)]),
            ([post()], [dict(reply(), published="not a time")]),
            ([post()], [dict(reply(), author=None)]),
        ]:
            with self.assertRaises(TransferError):
                ledger(threads, comments)

    def test_capture_accepts_digests_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            stamp = "20250314T081722Z"
            (root / "refreshed").mkdir()

            def save(path, rows):
                with gzip.open(root / path, "wb") as out:
                    for row in rows:
                        out.write(json.dumps(row).encode() + b"\n")

            save("confirmed-discussions.jsonl.gz", [post()])
            save("confirmed-comments.jsonl.gz", [reply()])
            path = f"refreshed/{stamp}-discussions.jsonl.gz"
            check = dict(id=1, article=7, digest=fingerprint(reply()))
            with patch("discussion_diff.ARCHIVE", root):
                save(path, [post(), check])
                self.assertEqual(audit(stamp), {"threads": 1, "comments": 1, "differences": {}})
                save(path, [post(), post(8, 0), check])
                self.assertEqual(audit(stamp, additions=[post(8, 0)])["differences"], {})
                self.assertEqual(
                    audit(stamp, additions=[post(9, 0)])["differences"],
                    {"newThreads": 1, "absentThreads": 1},
                )
                self.assertEqual(
                    audit(stamp, additions=[dict(post(8, 0), state="closed")])["differences"],
                    {"openedOrClosed": 1},
                )
                with self.assertRaises(TransferError):
                    audit(stamp, additions=[post(7, 0)])
                save(path, [post(), dict(check, digest="0" * 64)])
                self.assertEqual(audit(stamp)["differences"], {"changed": 1})
                for item in [
                    reply(),
                    dict(check, email=""),
                    dict(check, digest="bad"),
                    dict(check, id=False),
                ]:
                    save(path, [post(), item])
                    with self.assertRaises(TransferError):
                        audit(stamp)
                with self.assertRaises(TransferError):
                    audit("../" + stamp)


if __name__ == "__main__":
    unittest.main()
