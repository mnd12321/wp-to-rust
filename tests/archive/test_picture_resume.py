"""The private image proof may continue only against identical input."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proof_progress as progress
import verify_pictures as v


class Checkpoints(unittest.TestCase):
    def setUp(self):
        self.rows = [
            f"/wp-content/uploads/2026/12/p{i}.webp|" + str(i) * 64 + f"|{100 + i}" for i in range(1, 5)
        ]
        self.snapshot = ("v1", "8", "4|4", "a" * 64, False, self.rows)

    def test_only_complete_prefix_of_identical_inventory(self):
        marker = v.fingerprint(*self.snapshot)
        self.assertEqual(v.restart(None, marker, self.rows, False), (0, 0))
        token = v.ticket(marker, 2)
        self.assertEqual(v.restart(token, marker, self.rows, False), (2, 203))
        for i, replacement in enumerate(("v2", "9", "4|3", "b" * 64, True, list(reversed(self.rows)))):
            changed = list(self.snapshot)
            changed[i] = replacement
            stamp = v.fingerprint(*changed)
            self.assertNotEqual(stamp, marker)
            self.assertEqual(v.restart(token, stamp, self.rows, False), (0, 0))
        # Input changed beyond the completed prefix.
        altered = self.rows[:-1] + [self.rows[-1].replace("104", "105")]
        self.assertEqual(
            v.restart(token, v.fingerprint(*self.snapshot[:-1], altered), altered, False), (0, 0)
        )

    def test_invalid_offset_cannot_skip_any_requests(self):
        marker = v.fingerprint(*self.snapshot)
        token = v.ticket(marker, 2)
        for value in (token.replace("2:", "3:", 1), v.ticket(marker, 4), v.ticket(marker, 6)):
            self.assertEqual(v.restart(value, marker, self.rows, False), (0, 0))
        for data in (
            "",
            "-1",
            "0:" + marker,
            "9:bad",
            token + "\n",
            token + " --sample",
            "12345678901:" + marker,
        ):
            with self.assertRaises(RuntimeError):
                v.parse_ticket(data)

    def test_interruption_retains_only_an_owner_readable_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            token = v.ticket(v.fingerprint(*self.snapshot), 2)
            with self.assertRaisesRegex(RuntimeError, "lost"):
                with progress.cursor_file(base, "webp") as (prior, record):
                    self.assertIsNone(prior)
                    record(token)
                    with self.assertRaises(BlockingIOError):
                        with progress.cursor_file(base, "webp"):
                            self.fail("double writer")
                    raise RuntimeError("lost")
            [path] = list(base.iterdir())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_text(), token)
            with progress.cursor_file(base, "original") as (prior, _):
                self.assertIsNone(prior)
            with progress.cursor_file(base, "webp") as (prior, _):
                self.assertEqual(prior, token)
            self.assertFalse(path.exists())

    def test_ssh_break_and_retry_without_an_actual_network(self):
        token = v.ticket("d" * 64, 2)
        attempts = []

        def worker(options):
            attempts.append(options)
            before = "import sys; assert sys.stdin.buffer.read()==b'query'; "
            if len(attempts) == 1:
                reply = "print('Progress '+sys.argv[1]);sys.exit(90)"
            elif len(attempts) == 2:
                # A zero exit status without a confirmed final epoch is incomplete.
                reply = "print('Checked 3 in 4 s')"
            else:
                reply = "print('Full GET, type, length and digest OK 4 URLs 410 bytes 1 s')"
            return [sys.executable, "-IB", "-c", before + reply, token]

        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as logs:
            base = Path(folder).resolve()
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "Interrupted proof"):
                    progress.continued_readback(
                        worker, b"query", base, "original", "Full GET, type, length and digest OK "
                    )
            progress.continued_readback(
                worker, b"query", base, "original", "Full GET, type, length and digest OK "
            )
            self.assertRegex(attempts[0], r"^ --proof-code [a-f0-9]{64}$")
            self.assertEqual(attempts[1:], [attempts[0] + " --prior " + token] * 2)
            self.assertNotIn(token, logs.getvalue())
            self.assertFalse(list(base.iterdir()))

    def test_refuses_linked_state_without_opening_or_changing_it(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            with self.assertRaisesRegex(RuntimeError, "lost"):
                with progress.cursor_file(base, "original") as (_, record):
                    record(v.ticket("c" * 64, 2))
                    raise RuntimeError("lost")
            [path] = list(base.iterdir())
            parked = base / "sibling"
            path.rename(parked)
            path.symlink_to(parked)
            with self.assertRaises(RuntimeError):
                with progress.cursor_file(base, "original"):
                    self.fail("symlinked cursor")
            self.assertEqual(parked.read_text(), v.ticket("c" * 64, 2))


if __name__ == "__main__":
    unittest.main()
