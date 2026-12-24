import unittest
from copy import deepcopy

from catalog import encode_route
from discussion_diff import fingerprint, ledger
from increment_evidence import parse_uploads, reconcile
from target import TransferError


def photo(name="2026/07/한글.png"):
    key, path = encode_route(name)
    return dict(
        name=name,
        key=key.hex(),
        wire=path,
        size=20,
        mime="image/png",
        sha="1" * 64,
        width=21,
        height=13,
        owners=[[3, "full", 21, 13]],
    )


def thread(key, total):
    return {"article": key, "state": "open", "total": total}


def note(i):
    return dict(id=i, parent=0, article=1, author="가", content="확인", published="2026-01-01T12:34:56Z")


class Supplement(unittest.TestCase):
    def test_duplicate_path_and_sibling(self):
        first = photo()
        other = dict(
            photo(first["name"] + ".webp"), owners=[], width=28, mime="image/webp", sha="2" * 64
        )
        group = parse_uploads([other, first], {3: first["name"]})
        self.assertEqual(len(group), 2)
        self.assertEqual(group[0].owners, [])
        matching = parse_uploads([dict(other, width=first["width"]), first], {3: first["name"]})
        self.assertEqual(matching[0].owners, [[3, "webp:full", 21, 13]])
        for items in [
            [other],
            [first, first],
            [first, dict(other, name="2024/01/test.jpg")],
            [dict(first, width=22)],
            [dict(first, owners=[[4, "full", 21, 13]])],
            [dict(first, key="f" * 64)],
            [dict(first, wire=other["wire"])],
            [dict(first, owners=[])],
            [dict(first, owners=[[3, "unknown", 21, 13]])],
        ]:
            with self.assertRaises(TransferError):
                parse_uploads(items, {3: first["name"]})

    def test_append_reuses_existing_media_packs(self):
        from storage_audit import fresh_objects

        files = {"old": ("1" * 64, 101), "new": ("2" * 64, 91)}
        self.assertEqual(fresh_objects([(bytes.fromhex("1" * 64),)] * 2, files), {"new": files["new"]})
        with self.assertRaises(TransferError):
            fresh_objects([(None,)], files)

    def test_prior_and_new_parents_must_be_proven_in_the_same_article(self):
        root = note(7)
        other = dict(note(6), article=2)
        old = ledger([thread(1, 1), thread(2, 1)], [root, other])
        reply = dict(note(8), parent=7)
        nested = dict(note(9), parent=8)

        def run(group):
            final = [thread(1, 1 + len(group)), thread(2, 1)]
            snapshot = [
                *final,
                *(
                    dict(id=r["id"], article=r["article"], digest=fingerprint(r))
                    for r in (root, other, *group)
                ),
            ]
            return reconcile(
                old, snapshot, {r["article"]: {"comments": r["total"]} for r in final}, [], group
            )

        self.assertEqual(run([nested, reply]), {1: 2})
        for group in (
            [nested],
            [dict(reply, parent=6)],
            [dict(reply, parent=8)],
            [dict(reply, parent=9), note(9)],
            [dict(reply, parent=11)],
        ):
            with self.assertRaises(TransferError):
                run(group)

    def test_verified_append_only(self):
        old = ledger([thread(1, 1)], [note(7)])
        changes = [note(8)]
        current = {1: {"comments": 2}, 2: {"comments": 0}}
        new = [thread(2, 0)]
        snapshot = [
            thread(1, 2),
            *new,
            *(dict(id=i, article=1, digest=fingerprint(note(i))) for i in (7, 8)),
        ]
        self.assertEqual(reconcile(old, snapshot, current, new, changes), {1: 1})
        for delta in [
            [],
            changes * 2,
            [dict(note(8), content="수정")],
            [dict(note(8), parent=7)],
            [note(7)],
        ]:
            with self.assertRaises(TransferError):
                reconcile(old, snapshot, current, new, delta)
        for idx, values in [(0, dict(state="closed")), (2, dict(digest="f" * 64)), (3, dict(article=2))]:
            data = deepcopy(snapshot)
            data[idx].update(values)
            with self.assertRaises(TransferError):
                reconcile(old, data, current, new, changes)
