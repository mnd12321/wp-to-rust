"""The two load generators must send the same request mix and schedule."""

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/vultr"))
from mixed import FULL_SIZE, address, schedule
from split_probe import validate


class Workload(unittest.TestCase):
    def test_fixed_rates_and_control(self):
        for name, seconds, requests, edits, burst in [
            ("sample", 18, 700, 1, 2),
            ("probe", 45, 2195, 1, 4),
            ("full", 900, 36150, 5, 30),
        ]:
            plan, dates = schedule(name)
            self.assertEqual(
                (len(plan), sum(plan), len(dates), sum(n > 35 for n in plan)),
                (seconds, requests, edits, burst),
            )
            self.assertEqual(set(plan), {35, 70 if name == "sample" else 190})
            self.assertTrue(all(0 < a <= b < seconds for a, b in dates))
        with self.assertRaises(ValueError):
            schedule("production")

    def test_both_full_profiles_have_identical_reader_and_editor_timing(self):
        plan, edits = schedule("paired-full")
        self.assertEqual((plan, edits), schedule("full"))
        self.assertEqual(schedule("paired"), schedule("probe"))
        self.assertEqual(
            [n for n, p in enumerate(plan) if p == 190],
            list(range(210, 220)) + list(range(445, 455)) + list(range(690, 700)),
        )
        self.assertEqual(FULL_SIZE, (10403, 56800))
        workload = Counter(address(i, FULL_SIZE[0], {"url": "x", "thumb": "y"})[0] for i in range(sum(plan)))
        self.assertEqual(sum(workload.values()) - workload["media"], 25304)

    def test_tail_cannot_hide_incomplete_or_late_arrivals(self):
        good = [("article", False, 99.99, 300, 399.99, 40)] * 36150
        validate(good, 904.99)
        for bad, seconds in [
            (good[:-1], 900),
            (good, 905),
            ([("article", False, 100, 1, 101, 40)] * 36150, 900),
            ([("article", False, 0, 301, 301, 40)] * 36150, 900),
        ]:
            with self.assertRaises(RuntimeError):
                validate(bad, seconds)


if __name__ == "__main__":
    unittest.main()
