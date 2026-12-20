import unittest
from copy import deepcopy

from additions import extend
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
