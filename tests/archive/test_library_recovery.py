"""Synthetic library backup tests. No remote, database, photos, or real receipt."""

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/vultr"))
import library_recovery as lib
from restore_check import TransferError, read_rows


def entry(payload, kind="wp"):
    digest = hashlib.sha256(payload).hexdigest()
    return next(read_rows(f"{digest}-{kind}|{digest}|{len(payload)}"))


class Library(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.TemporaryDirectory()
        self.addCleanup(self.store.cleanup)
        self.root = Path(self.store.name)
        self.content = {entry(data): data for data in (b"abc", b"xyz", b"12345", b"seven77")}
        self.rows = sorted(self.content)
        self.called = 0

    def write(self, rows, f):
        self.called += 1
        f.write(b"".join(self.content[r] for r in rows))

    def test_saved_coverage_and_deterministic_boundaries(self):
        full = entry(b"edit", "full")
        self.assertEqual(
            lib.remaining([full, *self.rows], [self.rows[1], full]), [self.rows[0], *self.rows[2:]]
        )
        self.assertEqual(lib.remaining(self.rows, self.rows), [])
        for all_rows, saved in [
            ([full, *self.rows], []),
            (self.rows, [full]),
            (self.rows, [self.rows[1], self.rows[1]]),
            (self.rows, [(*self.rows[0][:3], 1)]),
            (self.rows + self.rows[-1:], []),
            ([(*self.rows[0][:2], "a" * 64, 3)], []),
            ([(self.rows[0][0], "../file", *self.rows[0][2:])], []),
        ]:
            with self.assertRaises(TransferError):
                lib.remaining(all_rows, saved)
        batches = list(lib.groups(self.rows, limit=7, count=2))
        self.assertEqual([x for batch in batches for x in batch], self.rows)
        self.assertTrue(all(len(a) <= 2 and sum(r[3] for r in a) <= 7 for a in batches))
        self.assertNotEqual(
            lib.pack_path(self.root, self.rows), lib.pack_path(self.root, self.rows[:-1])
        )

    def test_copy_once_recover_independently_check_every_byte(self):
        with self.assertRaises(TransferError):
            lib.obtain(self.root, self.rows, None)
        pack = lib.obtain(self.root, self.rows, self.write)
        self.assertEqual(pack.stat().st_mode & 0o077, 0)
        self.assertEqual(lib.obtain(self.root, self.rows, self.write), pack)
        self.assertEqual(lib.obtain(self.root, self.rows, None), pack)
        self.assertEqual(self.called, 1)
        lib.recover(pack, self.rows, self.root)
        self.assertEqual(list(self.root.iterdir()), [pack])
        original = pack.read_bytes()
        for changed in (original + b"x", original[:-1], b"X" + original[1:]):
            pack.write_bytes(changed)
            with self.assertRaises(TransferError):
                lib.obtain(self.root, self.rows, self.write)
            with self.assertRaises(TransferError):
                lib.recover(pack, self.rows, self.root)
        self.assertEqual(self.called, 1)
        pack.write_bytes(original)
        os.chmod(pack, 0o644)
        with self.assertRaises(TransferError):
            lib.obtain(self.root, self.rows, None)
        os.chmod(pack, 0o600)
        dest = self.root / "other"
        pack.rename(dest)
        pack.symlink_to(dest)
        with self.assertRaises(TransferError):
            lib.obtain(self.root, self.rows, self.write)
        self.assertEqual(self.called, 1)

    def test_short_and_corrupt_input_never_sealed(self):
        for output in (b"", b"unexpected", b"0" * sum(r[3] for r in self.rows)):
            with self.assertRaises(TransferError):
                lib.obtain(self.root, self.rows, lambda rows, f: f.write(output))
            self.assertEqual(list(self.root.iterdir()), [])

        def fail(rows, f):
            f.write(b"x")
            raise OSError

        with self.assertRaises(OSError):
            lib.obtain(self.root, self.rows, fail)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
