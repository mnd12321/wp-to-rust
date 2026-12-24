import unittest
from copy import deepcopy
from unittest.mock import Mock

from ingest import Record
from supplement import Increment, difference, new_labels
from target import TransferError
from test_bundle import example


class Later(unittest.TestCase):
    def test_only_a_different_well_formed_receipt_proves_a_conflict(self):
        from supplement import ReceiptMismatch

        batch = Increment("20260203T130020Z", [], [], [])
        packet = example()
        receipt = batch.digest(*packet)
        self.assertFalse(batch.status(Mock(return_value=""), *packet))
        self.assertTrue(batch.status(Mock(return_value=receipt), *packet))
        with self.assertRaises(ReceiptMismatch):
            batch.status(Mock(return_value="a" * 64), *packet)
        for query in (
            Mock(side_effect=TransferError("connection lost")),
            Mock(return_value=receipt[:-1]),
            Mock(return_value=receipt + "\n" + receipt),
        ):
            with self.assertRaises(TransferError) as failure:
                batch.status(query, *packet)
            self.assertNotIsInstance(failure.exception, ReceiptMismatch)

    def test_overlap_needs_identical_ids_and_images(self):
        packets = [{"id": 1, "path": "/a/"}, {"id": 2, "path": "/b/"}]
        threads = [{"article": 1}, {"article": 2}]
        images = [{"id": 5, "alt": "기호"}, {"id": 6, "alt": "그림"}]
        old = ([packets[0]], [threads[0]], [images[0]])
        self.assertEqual(
            difference((packets, threads, images), old), ([packets[1]], [threads[1]], images)
        )
        for key, value in [
            (0, {"id": 1, "path": "/other/"}),
            (1, {"article": 1, "open": True}),
            (2, {"id": 5, "alt": "수정"}),
        ]:
            altered = deepcopy(old)
            altered[key][0] = value
            with self.assertRaises(TransferError):
                difference((packets, threads, images), altered)

    def test_term_collision_after_decoding(self):
        prior = dict(id=1, kind="post_tag", slug="%ea%b0%80", name="변경")
        extra = dict(id=2, kind="post_tag", slug="new", name="추가")
        self.assertEqual(new_labels([prior], [extra, extra, prior]), [extra])
        for item in (
            dict(extra, id=1),
            dict(extra, name=prior["name"]),
            dict(extra, slug="%e1%84%80%e1%85%a1"),
            dict(extra, slug="%2f"),
            dict(extra, kind="category"),
            dict(extra, slug="."),
        ):
            with self.assertRaises(TransferError):
                new_labels([prior], [item])

    def test_atomic_copy_and_stable_receipt(self):
        args = example()
        photo = Record.create("2025/01/x.png", "1" * 64, 20, "image/png", [[3, "full", 2, 2]])
        x = Increment(
            "20260203T130020Z", [photo], [dict(id=3, kind="post_tag", slug="t", name="한글")], []
        )
        self.assertEqual(x.digest(*args), deepcopy(x).digest(*args))
        before = x.digest(*args)
        with self.assertRaises(TransferError):
            x.transact(Mock(), *args)
        photo.key = photo.digest + "-wp"
        self.assertEqual(before, x.digest(*args))
        sql = x.script(*args, expect=(7, 1))
        self.assertEqual(sql.count("\nBEGIN;\n"), 1)
        # psql still parses backslash commands in a skipped branch.
        opened = 0
        for line in sql.splitlines():
            if line.startswith("\\if "):
                opened += 1
            if line.startswith("\\endif"):
                opened -= 1
            if line == "\\.":
                self.assertEqual(opened, 0)
        self.assertEqual(opened, 0)
        self.assertEqual(sql.count("\nROLLBACK;"), 1)
        self.assertNotIn("한글", sql)
        self.assertNotIn("\nCOMMIT;", sql)
        self.assertLess(sql.index("LOCK TABLE"), sql.index("INSERT INTO reader_tags"))
        self.assertLess(sql.index("INSERT INTO wp_image_routes"), sql.index("INSERT INTO media("))
        self.assertLess(
            sql.index("INSERT INTO reader_comments"), sql.index("INSERT INTO wp_append_receipts")
        )
        self.assertIn(before, sql)
        self.assertNotEqual(before, x.digest([dict(args[0][0], author="changed")], *args[1:]))
