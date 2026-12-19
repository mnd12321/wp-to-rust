import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from catalog import encode_route
from storage_audit import compare, expected, static
from target import TransferError


def record(**fields):
    raw = "2022/02/가 나.PNG"
    key, route = encode_route(raw)
    sha = hashlib.sha256(b"exact").digest()
    base = dict(
        key=key,
        raw=raw,
        route=route,
        rank=1,
        size=5,
        ext="png",
        known=sha,
        owners=json.dumps([[5, "size", 50, 20], [10, "full", 50, 20]]),
        policy="keep",
        digest=sha,
        n=5,
        committed=1,
    )
    base.update(fields)
    return tuple(base.values())


def measured(**fields):
    key, _, path, *unused, sha, n, _ = record()
    base = dict(
        key=key.hex(),
        path=hashlib.sha256(path.encode()).hexdigest(),
        mime="image/png",
        policy="keep",
        object=sha.hex() + "-wp",
        digest=sha.hex(),
        size=str(n),
        owners="10,full,50,20;5,size,50,20",
    )
    base.update(fields)
    return tuple(base.values())


class ImageAudit(unittest.TestCase):
    def test_receipts(self):
        for changes in [
            dict(committed=0),
            dict(n=4),
            dict(size=4),
            dict(digest=None),
            dict(digest=b"w" * 32),
            dict(known=b"m" * 32),
            dict(ext="jpeg"),
            dict(key=b"x" * 32),
            dict(raw="2022/02/other.PNG"),
            dict(route="/wp-content/uploads/2022/02/가 나.PNG"),
        ]:
            with self.subTest(changes.keys()), self.assertRaises(TransferError):
                expected(record(**changes))
        self.assertEqual(expected(record()), expected(record(known=None)))

    def test_readback(self):
        index = dict([expected(record())])
        for changes in [
            dict(key="x" * 64),
            dict(path="x" * 64),
            dict(mime="image/jpeg"),
            dict(policy="hold"),
            dict(digest="e" * 64),
            dict(size="7"),
            dict(owners="5,size,50,20"),
            dict(owners="5,size,50,20;10,full,50,21"),
        ]:
            with self.subTest(changes.keys()), self.assertRaises(TransferError):
                compare(index.copy(), measured(**changes), {})
        objects = {}
        self.assertEqual(compare(index.copy(), measured(), objects), ("keep", 5))
        objects[measured()[4]] = ("e" * 64, 5)
        with self.assertRaises(TransferError):
            compare(index.copy(), measured(), objects)
        compare(index, measured(), {})
        with self.assertRaises(TransferError):
            compare(index, measured(), {})

    def test_backup_covers_shared_candidates_without_changing_policy(self):
        from storage_audit import backup_rows

        def fetch(query):
            self.assertIn(measured()[0], query)
            self.assertIn("f.object_key IS NULL", query)
            self.assertNotIn("UPDATE", query.upper())
            return "|".join(measured())

        rows = [record(policy="keep")]
        self.assertEqual(backup_rows(rows, fetch), {measured()[4]: (measured()[5], 5)})
        for values in (
            "",
            "|".join(measured(policy="review")),
            "|".join(measured(owners="")),
            "|".join(measured(size="18")),
        ):
            with self.assertRaises(TransferError):
                backup_rows(rows, lambda _: values)
        for bad in [[], [record(), record()], [record(committed=0)], [record(policy="hold")]]:
            with self.assertRaises(TransferError):
                backup_rows(bad, fetch)

    @patch("storage_audit.inventory")
    def test_static(self, mock):
        key, _, route, *rest = record()
        mock.return_value = [
            dict(
                fingerprint=key.hex(),
                path=route,
                mime="image/png",
                sha=hashlib.sha256(b"").hexdigest(),
                data="",
                owners=[],
            )
        ]
        line = "|".join(
            [
                key.hex(),
                hashlib.sha256(route.encode()).hexdigest(),
                "image/png",
                hashlib.sha256(b"").hexdigest(),
                "0",
                "[]",
            ]
        )
        target = SimpleNamespace(sql=lambda sql: line)
        self.assertEqual(static(target), 0)
        for corrupt in ("", line + "\n" + line, line.replace("|0|", "|1|"), line.replace("png", "svg")):
            with self.assertRaises(TransferError):
                static(SimpleNamespace(sql=lambda sql: corrupt))
