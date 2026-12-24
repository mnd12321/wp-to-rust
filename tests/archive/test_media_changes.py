import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from ingest import Record
from target import TransferError
from verify_media import prepare, supplemental_rows


class AddedImages(unittest.TestCase):
    def setUp(self):
        self.r = Record.create("2025/09/사진.png", "a" * 64, 98, "image/png", [[12, "large", 100, 200]])

    def test_original_wire_and_force_range_checks_for_added_images(self):
        (item,) = supplemental_rows([self.r])
        wire, tag, mime, length, sample, ticket = prepare(item, b"version-1", force_sample=True)
        self.assertEqual(
            (wire, tag, mime, length, sample),
            (self.r.path, '"' + self.r.digest + '"', self.r.mime, self.r.size, True),
        )
        self.assertNotEqual(ticket, prepare(item, b"version-2", force_sample=True)[-1])

    def test_reject_empty_duplicate_or_inconsistent_ledger(self):
        for rows in ([], [self.r, self.r]):
            with self.assertRaises(TransferError):
                supplemental_rows(rows)
        for key, value in [
            ("mime", "image/jpeg"),
            ("size", 0),
            ("fingerprint", "a" * 64),
            ("path", "https://example.invalid/upload.png"),
            ("digest", "broken"),
        ]:
            altered = deepcopy(self.r)
            setattr(altered, key, value)
            with self.assertRaises(TransferError):
                supplemental_rows([altered])


if __name__ == "__main__":
    unittest.main()
