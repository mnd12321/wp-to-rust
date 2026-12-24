"""Restart only after consecutive passes for the exact collection inventory."""

import io
import unittest
from collections import Counter
from contextlib import redirect_stdout
from unittest import mock

import verify_lists as check


class ListingReceipts(unittest.TestCase):
    def setUp(self):
        article = ("/car/story/".encode(), b"208")
        self.lists = {
            ("tag", "/tag/one/"): [article],
            ("author", "/author/a/"): [article],
            ("home", "/"): [article],
        }
        self.ledger = {b"208": ("208", "/car/story/", "기자", "제목", 1, 8)}
        self.pages = list(check.cases(self.lists, False))
        self.feeds = list(check.feed_cases(self.lists, self.ledger, False))
        self.stamp = ("release/", "17", "a" * 64)

    def test_changed_inputs_cancel_prior_passes(self):
        marker = check.inventory_digest(*self.stamp, False, self.pages)
        prior = check.progress_token(marker, 3)
        for vals in (
            ("different", "17", "a" * 64),
            ("release/", "18", "a" * 64),
            ("release/", "17", "b" * 64),
        ):
            changed = check.inventory_digest(*vals, False, self.pages)
            self.assertEqual(
                (0, Counter(), 0), check.completed_prefix(prior, changed, self.pages, False)
            )
        for flag, queue in (
            (True, self.feeds),
            (False, self.pages[:-1]),
            (False, list(reversed(self.pages))),
        ):
            changed = check.inventory_digest(*self.stamp, flag, queue)
            self.assertEqual(0, check.completed_prefix(prior, changed, queue, flag)[0])
        feeds = check.inventory_digest(*self.stamp, True, self.feeds)
        self.ledger[b"208"] = (*self.ledger[b"208"][:-1], 9)
        edited = list(check.feed_cases(self.lists, self.ledger, False))
        self.assertNotEqual(feeds, check.inventory_digest(*self.stamp, True, edited))

    def test_restore_even_when_halfway_through_a_pair(self):
        for flag, queue in ((False, self.pages), (True, self.feeds)):
            marker = check.inventory_digest(*self.stamp, flag, queue)
            counts = Counter()
            total = 0
            for n, case in enumerate(queue, 1):
                counts[(case[0], case[3 if flag else 4])] += 1
                total += len(case[2])
                if n < len(queue):
                    token = check.progress_token(marker, n)
                    self.assertEqual(
                        (n, counts, total), check.completed_prefix(token, marker, queue, flag)
                    )
            for n in (len(queue), len(queue) + 1):
                self.assertEqual(
                    (0, Counter(), 0),
                    check.completed_prefix(check.progress_token(marker, n), marker, queue, flag),
                )
            tampered = "2:" + check.progress_token(marker, 1).split(":")[1]
            self.assertEqual(0, check.completed_prefix(tampered, marker, queue, flag)[0])
            for bad in ("-1", "1:missing", "1:" + "c" * 64 + " --sample", "99999999999:" + "c" * 64):
                with self.assertRaises(ValueError):
                    check.completed_prefix(bad, marker, queue, flag)

    def test_failed_batch_cannot_advance_a_checkpoint(self):
        queue = self.pages * 167
        marker = check.inventory_digest(*self.stamp, False, queue)
        prior = check.progress_token(marker, 998)
        offset, done, total = check.completed_prefix(prior, marker, queue, False)

        def good(case):
            return case[0], case[4], len(case[2])

        def broken(case):
            if case is queue[999]:
                raise RuntimeError("interrupted test")
            return good(case)

        log = io.StringIO()
        with (
            redirect_stdout(log),
            mock.patch.object(check.time, "sleep"),
            self.assertRaisesRegex(RuntimeError, "interrupted test"),
        ):
            check.check_batches(queue, offset, done, total, marker, 2, broken)
        self.assertNotIn("Progress ", log.getvalue())
        offset, done, total = check.completed_prefix(prior, marker, queue, False)
        # Resume after the same prefix, this time with a working private reader.
        with redirect_stdout(log), mock.patch.object(check.time, "sleep"):
            done, total = check.check_batches(queue, offset, done, total, marker, 2, good)
        self.assertEqual(1002, total)
        self.assertEqual(1002, sum(done.values()))
        self.assertIn("Progress " + check.progress_token(marker, 1000), log.getvalue())
        self.assertNotIn("Progress " + check.progress_token(marker, 1002), log.getvalue())
