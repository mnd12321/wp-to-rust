import unittest
from copy import deepcopy

from additions import extend, feed_folder, merge_maps, reader_packets
from target import TransferError

TRUTH = dict(
    counts={1: 7},
    heads={1: {"title": "old"}},
    photos={9: ("/old.png", 100, 50)},
    authors={"기자": "/author/one/"},
)
POSTS = [dict(id=2, doc={"author": "기자", "featured": 10})]
HEADS = {2: {"title": "new"}}
PHOTOS = [dict(id=10, path="/new.jpg", width=640, height=480)]


class NewStories(unittest.TestCase):
    def test_approved_increases_start_at_original_thread_counts(self):
        from additions import count_updates

        old = {1: 2, 2: 0, 3: 9}
        added = [{"article": 2}, {"article": 1}, {"article": 2}]
        self.assertEqual(count_updates(old, added), {2: (0, 2), 1: (2, 3)})
        self.assertEqual(count_updates(old, []), {})
        self.assertEqual(old, {1: 2, 2: 0, 3: 9})
        with self.assertRaises(TransferError):
            count_updates(old, [{"article": 4}])

    def test_keeps_original_evidence_and_orders_by_source_time(self):
        def record(k, day):
            return dict(id=k, path=f"/a/{k}/", modified=f"2026-08-{day:02d}T12:30:00Z")

        original = [record(1, 12), record(2, 10)]
        more = [record(3, 11), record(4, 12)]
        self.assertEqual([p["id"] for p in merge_maps(original, more)], [4, 1, 3, 2])
        self.assertEqual([p["id"] for p in original], [1, 2])
        for bad in ([original[0]], [dict(more[0], path=original[1]["path"])], more * 2):
            with self.assertRaises(TransferError):
                merge_maps(original, bad)

    def test_requires_paired_feed_and_increment(self):
        capture = "20261215T010000Z"
        proof = "20261215T020000Z"
        self.assertIsNone(feed_folder(None, None))
        self.assertEqual(feed_folder([capture, proof], proof).name, "feeds-" + proof)
        for pair, stamp in [
            (None, proof),
            ([capture, proof], None),
            ([capture, proof], "../x"),
            (["../x", proof], proof),
            ([proof, capture], proof),
            ([proof, proof], capture),
        ]:
            with self.assertRaises(TransferError):
                feed_folder(pair, stamp)

    def test_verified_dimensions_are_bound_to_the_input_not_to_the_reader(self):
        p = dict(
            id=12, hash="hash", path="/a/1/", doc={"blocks": [dict(kind="image", variant="/a.jpg")]}
        )
        raw = dict(p, dimensions={"/a.jpg": [640, 480]})
        self.assertEqual(reader_packets([p], [raw]), [raw])
        self.assertNotIn("dimensions", p)
        for audit in [
            [],
            [raw, raw],
            [dict(raw, id=13)],
            [dict(raw, path="/b/2/")],
            [dict(raw, hash="new")],
            [dict(raw, doc={"blocks": []})],
            [dict(raw, dimensions={})],
            [dict(raw, dimensions={"/other.jpg": [640, 480]})],
            [dict(raw, dimensions={"/a.jpg": [True, 480]})],
            [dict(raw, dimensions={"/a.jpg": [640, 0]})],
            [dict(raw, dimensions={"/a.jpg": [640]})],
        ]:
            with self.assertRaises(TransferError):
                reader_packets([p], audit)
        with self.assertRaises(TransferError):
            reader_packets([p, p], [raw])

    def test_verified_reuse_and_new_attachments(self):
        truth = deepcopy(TRUTH)
        reused = dict(id=9, path="/old.png", width=100, height=50)
        extend(truth, POSTS, HEADS, PHOTOS + [reused])
        self.assertEqual(truth["counts"], {1: 7, 2: 0})
        self.assertEqual(truth["heads"], {1: TRUTH["heads"][1], 2: HEADS[2]})
        self.assertEqual(truth["photos"], {9: TRUTH["photos"][9], 10: ("/new.jpg", 640, 480)})

    def test_shadowing_fails_without_partial_mutation(self):
        for rows, heads, assets in [
            (POSTS, {}, PHOTOS),
            (POSTS, HEADS, PHOTOS + PHOTOS),
            (POSTS, HEADS, PHOTOS + [dict(PHOTOS[0], id=9)]),
            (POSTS + POSTS, HEADS, PHOTOS),
            (POSTS, HEADS, []),
            ([dict(id=1, doc=POSTS[0]["doc"])], {1: {}}, PHOTOS),
            ([dict(id=2, doc={"author": "다른 기자", "featured": 10})], HEADS, PHOTOS),
        ]:
            truth = deepcopy(TRUTH)
            with self.assertRaises(TransferError):
                extend(truth, rows, heads, assets)
            self.assertEqual(truth, TRUTH)
