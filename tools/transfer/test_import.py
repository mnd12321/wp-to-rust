import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from catalog import create, insert, finalize, encode_route, CatalogError
from ingest import wire_name, Record
from target import TransferError
from import_images import checked_record, pilot_records, audit_snapshot, read_snapshot

NAME = "2026/09/한글 +Blue-scaled.png"
ALT = NAME.replace("-scaled.", "-2x1.")
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(12)
DIGEST = hashlib.sha256(PNG).hexdigest()


def row(name, body=PNG):
    return dict(path=encode_route(name)[1], sha256=hashlib.sha256(body).hexdigest(), size=len(body))


class Intake(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        c = self.catalog = create(self.root / "c.sqlite")
        self.addCleanup(c.close)
        for name, kind in [(NAME, "full"), (ALT, "large")]:
            insert(
                c,
                encode_route(name)[0],
                len(PNG),
                bytes.fromhex(DIGEST),
                "png",
                "keep",
                [[7, kind, 2, 1]],
            )
            path = self.root / "uploads" / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(PNG)
        finalize(c)
        self.sample = [
            dict(
                id=7,
                bytes=len(PNG),
                digest=DIGEST,
                width=2,
                height=1,
                path=encode_route(NAME)[1],
                mime="image/png",
            )
        ]

    def test_pilot_requires_hash_and_actual_owner(self):
        self.assertEqual(len(pilot_records(self.catalog, self.sample)), 2)
        self.catalog.execute("UPDATE files SET owners='[]' WHERE id=?", (encode_route(ALT)[0],))
        self.assertEqual(len(pilot_records(self.catalog, self.sample)), 1)
        self.catalog.execute("UPDATE files SET owners='[]'")
        with self.assertRaises(TransferError):
            pilot_records(self.catalog, self.sample)

    def test_reject_swapped_inputs_and_paths(self):
        for line in [
            dict(row(NAME), size=40),
            dict(row(NAME), sha256="0" * 64),
            row("2026/09/not-found.png"),
        ]:
            with self.assertRaises((TransferError, CatalogError)):
                checked_record(self.catalog, line)
        for name in (
            "%2e%2e",
            "a%2fb.png",
            "x%5Cy.png",
            "%00.png",
            "%QQ.png",
            "../mal.png",
            "%2Ehidden.png",
            "a.png?q=1",
        ):
            with self.assertRaises((TransferError, CatalogError)):
                encode_route(wire_name("/wp-content/uploads/2026/09/" + name))
        self.assertEqual(wire_name("/wp-content/uploads/2026/09/a%252Fb.png"), "2026/09/a%2Fb.png")
        with self.assertRaises(TransferError):
            Record.create(NAME, DIGEST, len(PNG), "image/jpeg", [])

    def manifest(self, items):
        lines = "".join(json.dumps(r) + "\n" for r in items).encode()
        (self.root / "manifest.jsonl").write_bytes(lines)
        return hashlib.sha256(lines).hexdigest()

    def audit(self, items):
        return audit_snapshot(
            self.catalog, self.root, self.manifest(items), self.root / "test-index.sqlite"
        )

    def test_duplicate_and_partial_manifest_never_activate(self):
        for data in [[row(NAME), row(NAME)], [row(NAME)], []]:
            with self.assertRaises(TransferError):
                self.audit(data)

    def test_source_integrity_and_rehearsal(self):
        paths = [row(NAME), row(ALT)]
        report = self.audit(paths)
        self.assertEqual((report["paths"], report["objects"], report["quarantined"]), (2, 1, 0))
        self.assertEqual(report["savedBytes"], len(PNG))
        rec = list(read_snapshot(self.root / "test-index.sqlite"))
        self.assertEqual({r.path for r in rec}, {row(NAME)["path"], row(ALT)["path"]})

    def test_refuse_invalid_approval_or_manifest(self):
        self.manifest([row(NAME), row(ALT)])
        with self.assertRaises(TransferError):
            audit_snapshot(self.catalog, self.root, "b" * 64, self.root / "index.sqlite")

    def test_corrupt_and_symlink_fail(self):
        p = self.root / "uploads" / NAME
        p.write_bytes(b"x" * len(PNG))
        with self.assertRaises(TransferError):
            self.audit([row(NAME), row(ALT)])
        p.unlink()
        p.symlink_to(self.root / "uploads" / ALT)
        with self.assertRaises(TransferError):
            self.audit([row(NAME), row(ALT)])


if __name__ == "__main__":
    unittest.main()
