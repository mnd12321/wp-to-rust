import unittest

from wal_drill import TransferError, assert_cutoff, high_water


class Recovery(unittest.TestCase):
    def test_replay_only_at_correct_boundary(self):
        self.assertEqual(assert_cutoff("t|paused|t|t"), None)
        for observation in ["f|paused|t|t", "t|pause requested|t|t", "t|paused|f|t", "t|paused|t|f", ""]:
            with self.assertRaises(TransferError):
                assert_cutoff(observation)

    def test_replayed_sequences_may_jump_but_never_reuse_a_number(self):
        before = {"comments": 100, "content": 101}
        self.assertEqual(high_water(before, dict(before, content=133)), {"comments": 0, "content": 32})
        for bad in [
            dict(before, content=99),
            dict(before, comments=0),
            dict(unknown=777),
            dict(before, content=True),
        ]:
            with self.assertRaises(TransferError):
                high_water(before, bad)
