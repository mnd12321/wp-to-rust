"""Recovery boundary tests. Only generated text and temporary files, no remote."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/vultr"))
import restore_check as restore


class Recovery(unittest.TestCase):
    def test_scope(self):
        names = set(restore.TABLES + restore.OPTIONAL)
        extra = {"staff_invites", "automation_keys", "ability_keys"}
        self.assertTrue({"ability_receipts", "stock_names", "stock_versions"} <= names)
        self.assertEqual(names, set(restore.scope(names | extra)))
        for wrong in [names | {"unknown_table"}, names - {"articles"}]:
            with self.assertRaises(restore.TransferError):
                restore.scope(wrong)
        for name in extra:

            def count(statement):
                return "1" if statement.endswith(" FROM " + name) else "0"

            with self.assertRaises(restore.TransferError):
                restore.validate_exclusions(count, names | extra)
        restore.validate_exclusions(lambda q: "0", names | extra)

    def test_receipt(self):
        with tempfile.TemporaryDirectory() as root, patch.object(restore, "DIR", Path(root)):
            payload = b"test-only"
            digest = hashlib.sha256(payload).hexdigest()
            label = "20261219T000000Z-" + digest[:12] + ".dump"
            backup = Path(root) / label
            backup.write_bytes(payload)
            os.chmod(backup, 0o600)
            rows = list(restore.read_rows(digest + "-wp|" + digest + "|9"))
            self.assertEqual(restore.verified_dump(label), (backup, digest))
            with self.assertRaises(restore.TransferError):
                restore.verified_dump("../" + label)
            with self.assertRaises(restore.TransferError):
                restore.offline_input(backup, digest)
            restore.seal(backup, digest, "a" * 64, rows)
            receipt = backup.with_suffix(".verified.json")
            self.assertEqual(restore.offline_input(backup, digest), ("a" * 64, rows))
            restore.verify_registered(lambda _: restore.inventory_text(rows), rows, rows)
            for actual, required in [([], rows), (rows, rows + [("extra", "extra", "a" * 64, 1)])]:
                with self.assertRaises(restore.TransferError):
                    restore.verify_registered(lambda _: restore.inventory_text(actual), rows, required)
            original = json.loads(receipt.read_text())
            for obj in [
                "",
                original["objects"] + "\n" + original["objects"],
                "../name|" + digest + "|9",
            ]:
                receipt.write_text(json.dumps({**original, "objects": obj}))
                with self.assertRaises(restore.TransferError):
                    restore.offline_input(backup, digest)
            receipt.write_text(json.dumps(original))
            os.chmod(receipt, 0o644)
            with self.assertRaises(restore.TransferError):
                restore.offline_input(backup, digest)
            backup.write_bytes(b"replaced")
            with self.assertRaises(restore.TransferError):
                restore.verified_dump(label)


if __name__ == "__main__":
    unittest.main()
