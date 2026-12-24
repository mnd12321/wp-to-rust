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
        workload = Counter(
            address(i, FULL_SIZE[0], {"url": "x", "thumb": "y"})[0] for i in range(sum(plan))
        )
        self.assertEqual(sum(workload.values()) - workload["media"], 25304)

    def test_diagnosis_splits_the_sender_wait_from_header_and_payload(self):
        from mixed import Timing, diagnose

        sample = [
            Timing("media", False, 0, 0.01, 0.02, 0.04, 0.05, 0.09, 500),
            Timing("tag", True, 1.0, 1.125, 1.135, 1.155, 1.40, 1.46, 800),
            Timing("article", True, 1.01, 1.02, 1.16, 1.17, 1.18, 1.19, 100),
        ]
        groups = diagnose(sample)
        self.assertEqual(groups["all"]["records"], 3)
        self.assertEqual(groups["dynamic"]["records"], 2)
        self.assertEqual(groups["all"]["bytes"], 1400)
        self.assertEqual(groups["media"]["bytes"], 500)
        self.assertEqual(groups["regular"]["records"], 1)
        self.assertEqual(groups["burst"]["late"], 2)
        self.assertEqual(
            groups["burst"]["p95Ms"],
            {
                "producer": 125.0,
                "backpressure": 140.0,
                "executor": 20.0,
                "headers": 245.0,
                "body": 60.0,
            },
        )
        self.assertEqual(
            groups["regular"]["p95Ms"],
            {
                "producer": 10.0,
                "backpressure": 10.0,
                "executor": 20.0,
                "headers": 10.0,
                "body": 40.0,
            },
        )
        self.assertEqual(groups["dynamic"]["lateMain"], {"producer": 1, "backpressure": 1})
        self.assertEqual(diagnose([]), {})
        for bad in [
            sample[0]._replace(start=0),
            sample[0]._replace(nbytes=0),
            sample[1]._replace(headers=float("nan")),
            sample[0]._replace(kind="/unknown"),
        ]:
            with self.assertRaises(ValueError):
                diagnose([bad])

    def test_measure_checks_container_state_even_after_a_latency_failure(self):
        import subprocess

        from measure import checked_command

        # Shell fixtures have no SSH, compose or Docker access.
        fixture = """set -euo pipefail
        container_id() { echo "$1"; }
        docker(){ printf '%s\\n' "$4" >&2; printf '%s\\n' "$status"; }
        """
        for exitcode, status, expected in [
            (0, "true/false/0", 0),
            (7, "true/false/0", 7),
            (0, "true/true/0", 99),
            (0, "true/false/1", 99),
            (0, "false/false/0", 99),
        ]:
            script = checked_command(f"(exit {exitcode})").replace(
                "site/ops/compose.sh ps -q", "container_id"
            )
            result = subprocess.run(
                ["bash", "-c", fixture + f"status={status}\n" + script], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, expected)
            if expected != 99:
                self.assertIn("no OOM", result.stdout)
                self.assertEqual(result.stderr.splitlines(), ["site", "gateway", "db"])
            else:
                self.assertNotIn("no OOM", result.stdout)

    def test_per_service_cpu_time_is_limited_to_the_three_disposable_containers(self):
        from mixed import group_paths, seconds_spent, usage_us

        self.assertEqual(usage_us("usage_usec 123456\nuser_usec 900\nsystem_usec 98\n"), 123456)
        for bad in ("", "user_usec 1\n", "usage_usec -9", "usage_usec 3\nusage_usec 4"):
            with self.assertRaises(ValueError):
                usage_us(bad)
        ident = "a" * 64
        self.assertEqual(
            [str(x) for x in group_paths(ident)],
            [
                f"/sys/fs/cgroup/system.slice/docker-{ident}.scope/cpu.stat",
                f"/sys/fs/cgroup/docker/{ident}/cpu.stat",
            ],
        )
        for bad in ("", "a" * 12, "../" + ident, "A" * 64):
            with self.assertRaises(ValueError):
                group_paths(bad)
        before = {"site": 0, "db": 2000, "gateway": 70}
        after = {"site": 1212345, "db": 43212, "gateway": 1070}
        self.assertEqual(seconds_spent(before, after), {"site": 1.212, "db": 0.041, "gateway": 0.001})
        for unavailable in (None, {}, {"site": 100}, dict(after, db=5)):
            self.assertIsNone(seconds_spent(before, unavailable))

    def test_control_uses_a_local_ephemeral_socket_and_no_remote_assets(self):
        from contextlib import closing
        from http.client import HTTPConnection

        from split_probe import immediate

        with immediate() as stub:
            host, port = stub.server_address
            self.assertEqual(host, "127.0.0.1")
            self.assertNotIn(port, (4280, 4281))
            with closing(HTTPConnection(host, port, timeout=2)) as conn:
                for path in ["/tag/market1/", "/feed/", "/car/fixture-14/?amp=1"]:
                    conn.request("GET", path)
                    res = conn.getresponse()
                    self.assertEqual(res.status, 200)
                    self.assertEqual(res.getheader("x-reader-control"), "local")
                    self.assertEqual(res.getheader("cache-control"), "no-store")
                    self.assertEqual(res.read(), b"ok")
        self.assertEqual(stub.socket.fileno(), -1)

    def test_recovery_window_never_moves_a_late_burst_into_the_quiet_sample(self):
        from mixed import Timing, periods

        plan = [1, 36] + [1] * 31
        rows = []
        for s, rate in enumerate(plan):
            for i in range(rate):
                due = 100 + s + i / rate
                start = due + (1 if rate > 1 and not i else 0)
                rows.append(
                    Timing(
                        "article" if i % 2 == 0 else "media",
                        rate > 1,
                        due,
                        due,
                        due,
                        start,
                        start + 0.01,
                        start + 0.02,
                        100,
                    )
                )
        quiet, burst, after, tail = periods(rows, plan, 100)
        self.assertEqual(
            [v["phase"] for v in (quiet, burst, after, tail)], ["base", "burst", "recovery", "base"]
        )
        self.assertEqual([v["due"] for v in (quiet, burst, after, tail)], [1, 36, 30, 1])
        self.assertEqual([v["started"] for v in (quiet, burst, after, tail)], [1, 35, 31, 1])
        self.assertEqual(burst["late"], 1)
        self.assertEqual(burst["bodyBytes"], 3600)
        self.assertEqual(after["late"], 0)
        self.assertEqual(burst["dynamic"], [18, 20, 1020])
        self.assertEqual(burst["media"], [18, 20, 20])
        self.assertEqual(quiet["media"], [0, None, None])
        with self.assertRaises(ValueError):
            periods(rows[:-1], plan, 100)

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
