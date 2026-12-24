"""Replay only the same public document with its response policies."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / d) for d in ("tests/archive", "tools/transfer")]
from target import TransferError
from verify_analytics import provenance, response_policy, run_container, tags


class Proof(unittest.TestCase):
    def test_only_numeric_report_of_expected_length(self):
        a = "probe article 1 1 1 1 0 0 0 1 0 0 0 1 0 0"
        b = "probe home 1 1 1 1 0 0 0 0 0 0 0 0 0 0"
        result = provenance("secret\n" + a + "\n" + b + "\n", 1)
        self.assertEqual(result, (2, 2, 2, 2, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0))
        for text in (
            a,
            a + "\n" + a,
            a + "\n" + b + " tag",
            a + "\n" + b.replace(" 1", " 1234"),
            b + "\n" + a + "\n" + b,
        ):
            with self.assertRaises(TransferError):
                provenance(text, 1)

    def test_one_script_for_each_loader_in_markup(self):
        sample = '<script src="https://www.googletagmanager.com/gtm.js?id=sample-manager"></script>'
        direct = '<script src="https://www.googletagmanager.com/gtag/js?id=sample-tag"></script>'
        header = '<script>window.dataLayer.push({"gtm.start":1})</script>'
        combined = sample + direct + header
        self.assertEqual(tags(combined, False).count("gtm.start"), 1)
        for page in (combined + sample, combined + direct, header, header + direct, header + sample):
            with self.assertRaises(TransferError):
                tags(page, False)


class Sandbox(unittest.TestCase):
    def test_expired_client_cleans_only_own_container(self):
        for reference in ("a" * 64, "named", "a" * 65, "", "-f"):
            with self.subTest(reference=reference), patch("verify_analytics.subprocess.run") as execute:

                def timeout(cmd, **kw):
                    if cmd[1] == "rm":
                        return
                    self.assertEqual(cmd[:2], ["docker", "run"])
                    self.assertIn("--init", cmd)
                    self.assertIn("--rm", cmd)
                    self.assertEqual(kw["input"], b"private")
                    self.assertTrue(kw["capture_output"])
                    self.assertEqual(kw["timeout"], 27)
                    path = Path(cmd[cmd.index("--cidfile") + 1])
                    self.assertFalse(path.exists())
                    self.assertEqual(path.parent.stat().st_mode & 0o077, 0)
                    path.write_text(reference)
                    raise subprocess.TimeoutExpired(cmd, 27)

                execute.side_effect = timeout
                with self.assertRaises(subprocess.TimeoutExpired):
                    run_container(["--network", "none", "example"], b"private", 27)
                if reference == "a" * 64:
                    self.assertEqual(execute.call_args.args[0], ["docker", "rm", "-f", reference])
                else:
                    self.assertEqual(execute.call_count, 1)

    def test_normal_finish_leaves_cleanup_to_docker(self):
        with patch("verify_analytics.subprocess.run") as execute:
            self.assertIs(run_container(["example"], b"", 33), execute.return_value)
            self.assertEqual(execute.call_count, 1)


class Policies(unittest.TestCase):
    def setUp(self):
        self.headers = {
            "cache-control": "public, max-age=0, must-revalidate",
            "cloudflare-cdn-cache-control": "no-store",
            "content-security-policy": "base-uri 'self'; frame-ancestors 'self'",
            "content-type": "text/html; charset=utf-8",
            "x-frame-options": "SAMEORIGIN",
            "x-content-type-options": "nosniff",
            "referrer-policy": "strict-origin-when-cross-origin",
            "content-length": "4",
            "x-reader-cache": "hit",
        }

    def row(self, **changes):
        return {"headers": self.headers, "text": "test", "status": 200, **changes}

    def test_exact_public_metadata(self):
        result = response_policy(self.row(), "test")
        self.assertEqual(
            result,
            {k: v for k, v in self.headers.items() if k not in ("x-reader-cache", "content-length")},
        )

    def test_not_a_different_page_session_or_cookie(self):
        for row in [
            self.row(text="new"),
            self.row(status=301),
            *[
                self.row(headers=self.headers | {k: v})
                for k, v in (
                    ("cache-control", "private, no-store"),
                    ("cloudflare-cdn-cache-control", "public"),
                    ("set-cookie", "id=test"),
                    ("content-type", "application/json"),
                    ("content-security-policy", "default-src *"),
                    ("content-length", "2"),
                    ("location", "/"),
                )
            ],
        ]:
            with self.assertRaises(TransferError):
                response_policy(row, "test")


if __name__ == "__main__":
    unittest.main()
