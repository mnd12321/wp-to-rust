"""Offline editor evidence must cover the exact archive, including the supplement."""

import copy
import unittest

from restored_editor import Ledger, TransferError, fingerprint, prove_initial


def story(key=1):
    return {
        "id": key,
        "hash": "a" * 64,
        "doc": {
            "blocks": [
                {"kind": "paragraph", "html": "첫 문단", "sourceKey": "b" * 64},
                {
                    "kind": "image",
                    "asset": 4,
                    "variant": "/img/example.jpg",
                    "alt": "사진",
                    "sourceKey": "c" * 64,
                },
            ]
        },
    }


class FirstVersion(unittest.TestCase):
    def setUp(self):
        self.post = story()
        self.post.update(
            path="/car/test/",
            guid="sample",
            source=["p", "image"],
            dimensions={"/img/example.jpg": [640, 360]},
        )
        self.post["doc"]["blocks"][0]["html"] = '<a href="/car/test/">기사</a>'
        self.first = copy.deepcopy(self.post)
        self.first["doc"]["blocks"][0]["html"] = (
            '<a href="/car/test/" rel="noopener noreferrer">기사</a>'
        )
        self.first["doc"]["blocks"][1].pop("variant")
        self.media = {4: ("/img/example.jpg", 640, 360)}

    def test_only_exact_reconstruction(self):
        self.assertEqual(prove_initial(self.post, self.first, self.media), (1, 1))
        for photo in [("/img/different.jpg", 640, 360), ("/img/example.jpg", 640, 361)]:
            with self.assertRaises(TransferError):
                prove_initial(self.post, self.first, {4: photo})
        for change in [
            {"html": '<a href="/car/fake/" rel="noopener noreferrer">기사</a>'},
            {"html": '<a href="/car/test/" rel="nofollow">기사</a>'},
            {"html": '<a href="/car/test/" rel="noopener noreferrer">다른 글</a>'},
            {"sourceKey": "d" * 64},
        ]:
            altered = copy.deepcopy(self.first)
            altered["doc"]["blocks"][0].update(change)
            with self.assertRaises(TransferError):
                prove_initial(self.post, altered, self.media)
        for key in ("source", "guid", "path", "id", "hash"):
            with self.assertRaises(TransferError):
                prove_initial(self.post, {**self.first, key: None}, self.media)


class Projection(unittest.TestCase):
    def test_offline_completion_and_order(self):
        a, b = story(), story(2)
        s = Ledger([b, a])
        self.assertEqual(s.header()["blocks"], {"paragraph": 2, "image": 2})
        self.assertEqual(s.header()["stories"], 2)
        with self.assertRaises(TransferError):
            s.finish()
        for p in (a, b):
            s.take(p["id"], p["hash"], p["doc"]["blocks"])
        s.finish()

    def test_missing_duplicate_and_new_rows(self):
        p = story()
        with self.assertRaises(TransferError):
            Ledger([p, p])
        with self.assertRaises(TransferError):
            Ledger([])
        for q in (story(2), story()):
            s = Ledger([p])
            if q["id"] == 1:
                s.take(1, p["hash"], p["doc"]["blocks"])
            with self.assertRaises(TransferError):
                s.take(q["id"], q["hash"], q["doc"]["blocks"])

    def test_reject_changed_source_structure_or_assets(self):
        p = story()
        ref = p["doc"]["blocks"]
        for change in [
            {"variant": "/img/new.jpg"},
            {"asset": 5},
            {"alt": ""},
            {"credit": "새 출처"},
            {"sourceKey": "d" * 64},
            {"unknown": ""},
        ]:
            probe = copy.deepcopy(ref)
            probe[-1].update(change)
            with self.assertRaises(TransferError):
                Ledger([p]).take(1, p["hash"], probe)
        with self.assertRaises(TransferError):
            Ledger([p]).take(1, "e" * 64, ref)
        with self.assertRaises(TransferError):
            Ledger([p]).take(1, p["hash"], ref[::-1])
        with self.assertRaises(TransferError):
            Ledger([p]).take(1, p["hash"], ref[:1])

    def test_only_serde_defaults_are_equivalent(self):
        blocks = story()["doc"]["blocks"]
        restored = copy.deepcopy(blocks)
        restored[0].update(level=0, variant=None, caption="", asset=None)
        self.assertEqual(fingerprint(restored), fingerprint(blocks))
        for fields in [{"level": False}, {"asset": "4"}, {"sourceKey": None}, {"kind": "embed"}]:
            invalid = copy.deepcopy(restored)
            invalid[0].update(fields)
            with self.assertRaises(TransferError):
                fingerprint(invalid)
