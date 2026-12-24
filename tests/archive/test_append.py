"""Private snapshot guards. No connection or source material needed."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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


class IncrementReader(unittest.TestCase):
    def setUp(self):
        self.env = dict(
            ECON_TEST_RUN="12345678901", ECON_LOOP_PORT="4281", ECON_INTEGRATION_TEST="disposable"
        )

    def test_only_temporary_increment_reader_can_use_missing_view(self):
        from offline_reader import increment_captions

        for field, bad in (
            ("ECON_TEST_RUN", ""),
            ("ECON_LOOP_PORT", "4280"),
            ("ECON_INTEGRATION_TEST", ""),
        ):
            sql = Mock()
            with self.assertRaises(TransferError):
                increment_captions({**self.env, field: bad}, sql)
            sql.assert_not_called()

    def test_old_copy_installs_only_caption_view_and_checks_read_only_grant(self):
        from offline_reader import increment_captions

        sql = Mock(side_effect=["t", "", "t"])
        increment_captions(self.env, sql)
        self.assertEqual(sql.call_count, 3)
        migration = app.db.BASE / "site/migrations/039_captions.sql"
        self.assertEqual(sql.call_args_list[1].args[0], migration.read_text())
        self.assertIn("security_barrier", sql.call_args.args[0])
        self.assertIn("has_table_privilege", sql.call_args.args[0])

    def test_current_view_is_never_replaced_and_wrong_privileges_fail(self):
        from offline_reader import increment_captions

        sql = Mock(side_effect=["f", "t"])
        increment_captions(self.env, sql)
        self.assertEqual(sql.call_count, 2)
        self.assertTrue(all(call.args[0].lstrip().startswith("SELECT") for call in sql.call_args_list))
        for answers in (["f", "f"], ["t", "", "f"]):
            with self.assertRaises(TransferError):
                increment_captions(self.env, Mock(side_effect=answers))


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
