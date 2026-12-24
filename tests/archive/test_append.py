"""Private snapshot guards. No connection or source material needed."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/vultr"))
import append_public as app
import rehearse_increment as drill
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
    env = {"ECON_TEST_RUN": "12345678901", "ECON_INTEGRATION_TEST": "disposable"}
    tx = (
        "\\set ON_ERROR_STOP on\nBEGIN;\n"
        "LOCK TABLE articles,media IN SHARE ROW EXCLUSIVE MODE NOWAIT;\nCOMMIT;\n"
    )
    busy = b'ERROR:  55P03: could not obtain lock on relation "articles"'

    def test_retry_only_for_a_confirmed_local_transaction_lock(self):
        locked = Mock(returncode=3, stderr=self.busy)
        saved = Mock(returncode=0, stdout=b"1 1 0\n")
        with (
            patch("subprocess.run", side_effect=[locked, saved]) as attempt,
            patch.object(drill.db, "run", return_value=b"") as barrier,
        ):
            self.assertEqual(drill.Replica(self.env).sql(self.tx), "1 1 0")
            self.assertEqual(attempt.call_count, 2)
            for call in attempt.call_args_list:
                self.assertEqual(call.kwargs["input"], self.tx.encode())
            barrier.assert_called_once()
            self.assertIn(
                b"LOCK TABLE articles,media IN SHARE ROW EXCLUSIVE MODE;ROLLBACK;",
                barrier.call_args.args[2],
            )
        with (
            patch("subprocess.run", return_value=locked) as attempt,
            patch.object(drill.db, "run", return_value=b"") as barrier,
            self.assertRaises(TransferError),
        ):
            drill.Replica(self.env).sql(self.tx)
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual(barrier.call_count, 2)
        for code, message in [(2, self.busy), (3, b"connection lost"), (3, b"ERROR:  55P03: timeout")]:
            with (
                patch("subprocess.run", return_value=Mock(returncode=code, stderr=message)) as attempt,
                patch.object(drill.db, "run") as barrier,
                self.assertRaises(TransferError),
            ):
                drill.Replica(self.env).sql(self.tx)
            attempt.assert_called_once()
            barrier.assert_not_called()

    def test_damaged_thread_and_checkpoint_need_their_own_failure(self):
        with drill.expected_rejection("thread"):
            raise drill.Rejected("thread")
        for error in (drill.Rejected("checkpoint"), TransferError("transport"), None):
            with self.assertRaises(TransferError), drill.expected_rejection("thread"):
                if error:
                    raise error

    def test_no_retry_path_for_unrecognized_projects_or_lock_statements(self):
        for env, tx in [
            ({}, self.tx),
            ({}, "SELECT 1;"),
            (dict(self.env, ECON_TEST_RUN="other"), self.tx),
            (self.env, self.tx.replace("BEGIN;", "")),
            (self.env, self.tx.replace("COMMIT;", "")),
            (self.env, self.tx.replace("media", "other.media")),
            (self.env, self.tx.replace("COMMIT;", "SELECT 1 FOR UPDATE NOWAIT;\nCOMMIT;")),
        ]:
            with patch("subprocess.run") as attempt, patch.object(drill.db, "run") as query:
                with self.assertRaises(TransferError):
                    drill.Replica(env).sql(tx)
            attempt.assert_not_called()
            query.assert_not_called()

    def test_expected_rollback_is_not_a_transport_or_lock_failure(self):
        from rehearse_increment import diagnose

        for error, kind in [
            (b'ERROR:  55P03: could not obtain lock on relation "example"', "busy"),
            (b"ERROR:  55P03: canceling statement due to lock timeout", "unrecognized"),
            (b"ERROR:  P0001: Append checkpoint changed\nCONTEXT: detail", "checkpoint"),
            (b"ERROR:  P0001: Append checkpoint changed\nERROR:  XX000: unknown", "unrecognized"),
            (b"ERROR:  P0001: Missing imported article or invalid thread", "thread"),
            (b"ERROR:  00000: Append checkpoint changed", "unrecognized"),
            (b"DETAIL:  P0001: Append checkpoint changed", "unrecognized"),
            (b"ERROR:  P0001: stale source", "unrecognized"),
            (b"connection closed", "unrecognized"),
        ]:
            self.assertEqual(diagnose(error), kind)
