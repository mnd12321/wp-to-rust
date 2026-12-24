"""The VM trial accepts code and an aggregate digest, never a recovery archive."""

import io
import sys
import tarfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "infra/vultr"), str(BASE / "tests/archive")]
import reader_host as host
import rehearse_reader as send
from target import TransferError


class CodeEnvelope(unittest.TestCase):
    def test_explicit_files_only(self):
        data = send.envelope(b"simulated-release")
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            names = archive.getnames()
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(set(names), set(send.EXTRA) | {"release.tar"})
            self.assertEqual(archive.extractfile("release.tar").read(), b"simulated-release")
            for member in archive:
                self.assertTrue(member.isfile())
                self.assertEqual(member.mode, 0o644)
                self.assertNotIn("..", Path(member.name).parts)
                if member.name != "release.tar":
                    self.assertRegex(
                        member.name,
                        r"^(site/src/bin|tests/archive|infra/(reader|vultr))/[a-z0-9_.A-Z]+$",
                    )
                    self.assertEqual(
                        archive.extractfile(member).read(), (BASE / member.name).read_bytes()
                    )
        self.assertEqual(data, send.envelope(b"simulated-release"))

    def test_digests_and_scope_before_contact(self):
        sig = "4" * 64
        program = send.command(sig, sig, sig)
        self.assertIn("flock -n", program)
        self.assertIn("mktemp -d", program)
        self.assertNotIn("restart.sh", program)
        self.assertNotIn("--deploy", program)
        self.assertNotIn("docker pull", program)
        for bad in ("", sig + "\\n", "not_a_digest", "f" * 63, "-" * 64, "a" * 63 + ";"):
            for at in range(3):
                values = [sig] * 3
                values[at] = bad
                with self.assertRaises(TransferError):
                    send.command(*values)

    def test_proof_runs_only_from_new_temporary_project(self):
        parent = Path("/opt/econ-rust")
        for path in (
            parent,
            parent / "current",
            parent / ".reader.",
            parent / ".reader.abcd",
            parent / "releases/something",
            parent / ".reader.AAAAAAA!",
        ):
            with self.assertRaises(TransferError):
                host.check_root(path, "b" * 64)
        with self.assertRaises(TransferError):
            host.check_root(BASE, "b" * 64)

    def test_only_read_commands_on_current_stack(self):
        origin = Path("/opt/econ-rust/releases") / ("6" * 12 + ".stage")
        instance = host.Source(origin)
        for bad in (
            ["site/ops/compose.sh", "down", "-v"],
            ["site/ops/compose.sh", "exec", "-T", "site", "bash"],
            ["bash", "-ec", "select"],
        ):
            with self.assertRaises(TransferError):
                instance.command(bad)
        self.assertEqual(instance.command(host.PHOTOS)[0], str(origin / "site/ops/compose.sh"))
        for bad in (Path("/"), BASE, origin.parent / "current", Path("/tmp") / origin.name):
            with self.assertRaises(TransferError):
                host.Source(bad)


if __name__ == "__main__":
    unittest.main()
