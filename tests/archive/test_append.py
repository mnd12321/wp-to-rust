"""Private snapshot guards. No connection or source material needed."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/vultr"))
import append_public as app
from target import TransferError

CAPTURE = "20260814T010000Z"
PROOF = "20260814T010100Z"
META = "20260814T010200Z"
COMMENTS = "20260814T010300Z"


class Cutoff(unittest.TestCase):
    def test_new_publication_or_changed_discussion_blocks(self):
        old = {1: dict(sha="1")}
        for newer, differences in [
            ({2: dict(sha="1")}, {}),
            ({1: dict(sha="2")}, {}),
            (old, {"openedOrClosed": 1}),
            (old, {"added": 1}),
            (old, {}),
        ]:
            with (
                patch.object(app, "metadata", side_effect=[old, newer]),
                patch.object(app, "audit", return_value=dict(differences=differences, threads=1)),
                patch.object(app, "load", return_value=[]),
            ):
                if old == newer and not differences:
                    self.assertEqual(app.source(CAPTURE, PROOF, META, COMMENTS), 1)
                else:
                    with self.assertRaises(TransferError):
                        app.source(CAPTURE, PROOF, META, COMMENTS)

    def test_wrong_cutoff_rejected_before_reading(self):
        for args in [
            (CAPTURE, PROOF, CAPTURE, COMMENTS),
            (CAPTURE, PROOF, META, CAPTURE),
            ("../outside", PROOF, META, COMMENTS),
            (CAPTURE, "20261401T000000Z", META, COMMENTS),
        ]:
            with patch.object(app, "metadata") as read:
                with self.assertRaises(TransferError):
                    app.source(*args)
                read.assert_not_called()

    def test_recovery_and_destination_must_match(self):
        tables = {"approved"}
        with (
            patch.object(app.db, "db_digest", return_value="a"),
            patch.object(app, "revision", return_value=b"one"),
        ):
            for receipt, build in [("b", b"one"), ("a", b"two")]:
                with self.assertRaises(TransferError):
                    app.unchanged(None, tables, receipt, build)
            app.unchanged(None, tables, "a", b"one")


class Cause(unittest.TestCase):
    def test_expected_rollback_is_not_a_transport_or_lock_failure(self):
        from continue_public import diagnose

        for error, kind in [
            (b'ERROR:  55P03: could not obtain lock on relation "example"', "busy"),
            (b"ERROR:  55P03: canceling statement due to lock timeout", "unrecognized"),
            (b"ERROR:  P0001: Append checkpoint changed\nCONTEXT: detail", "checkpoint"),
            (b"ERROR:  P0001: Missing imported article or invalid thread", "thread"),
            (b"ERROR:  00000: Append checkpoint changed", "unrecognized"),
            (b"DETAIL:  P0001: Append checkpoint changed", "unrecognized"),
            (b"ERROR:  P0001: stale source", "unrecognized"),
            (b"connection closed", "unrecognized"),
        ]:
            self.assertEqual(diagnose(error), kind)
