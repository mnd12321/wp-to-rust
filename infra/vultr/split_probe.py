"""Run an isolated diagnostic from a separate machine over a pinned, temporary SSH forward.

The 4281 project is disposable. No public address, credentials or writes are accepted
from this process. Both editors and the resource sampler stay on the test VM.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path

from deploy import package
from measure import PRIVATE, SETUP

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
sys.path.insert(0, str(BASE / "tests/load"))
from mixed import FULL_SIZE, address, percent, schedule
from target import private_argv

PROFILE = "Synthetic reader ready "
VAULT = r"/wp-content/uploads/20\d\d/[\d]{2}/[a-f0-9]{64}(?:-480)?\.(?:png|webp)"


def validate(rows, duration):
    if len(rows) != sum(schedule("paired-full")[0]) or duration >= 905:
        raise RuntimeError("Incomplete test or duration overrun")
    if percent([row[2] for row in rows]) >= 100:
        raise RuntimeError("Delayed arrival p95 at least 100ms")
    dynamic = [row[3] for row in rows if row[0] != "media"]
    if not dynamic or percent(dynamic) > 300:
        raise RuntimeError("End-to-end dynamic service p95 above 300ms")


def readers(tunnel, photo, profile):
    plan, _ = schedule(profile)
    worker = threading.local()
    outstanding = threading.BoundedSemaphore(32)

    def read(index, due, burst):
        try:
            if tunnel.poll() is not None:
                raise RuntimeError("The private project has already stopped")
            if not hasattr(worker, "client"):
                worker.client = HTTPConnection("127.0.0.1", 4281, timeout=12)
            start = time.monotonic()
            kind, route = address(index, FULL_SIZE[0], photo)
            worker.client.request("GET", route)
            res = worker.client.getresponse()
            data = res.read()
            end = time.monotonic()
            if (
                res.status != 200
                or not data
                or "no-store" not in res.getheader("cache-control", "")
                or "noindex" not in res.getheader("x-robots-tag", "")
            ):
                raise RuntimeError("Unexpected private response")
            return kind, burst, (start - due) * 1000, (end - start) * 1000, (end - due) * 1000, len(data)
        finally:
            outstanding.release()

    tasks = []
    checked = 0
    with ThreadPoolExecutor(max_workers=22) as pool:
        tunnel.stdin.write("start\n")
        tunnel.stdin.flush()
        begin = time.monotonic()
        for second, rate in enumerate(plan):
            if second and (second % 30 == 0 or rate != plan[second - 1]):
                # Consume only the completed prefix. Slow samples stay in the
                # distribution and will be counted at the next checkpoint.
                rows = []
                while checked < len(tasks) and tasks[checked].done():
                    rows.append(tasks[checked].result())
                    checked += 1
                print(
                    "Sender at",
                    second,
                    "completed prefix",
                    checked,
                    "outstanding",
                    len(tasks) - checked,
                    "interval p95 arrival/service/elapsed ms",
                    [percent([r[i] for r in rows]) for i in (2, 3, 4)],
                    flush=True,
                )
            burst = rate > 35
            for j in range(rate):
                due = begin + second + j / rate
                time.sleep(max(0, due - time.monotonic()))
                if not outstanding.acquire(timeout=2):
                    raise RuntimeError("Tunnel saturated")
                tasks.append(pool.submit(read, len(tasks), due, burst))
        rows = [t.result() for t in tasks]
    duration = time.monotonic() - begin
    tunnel.stdin.write("done\n")
    tunnel.stdin.flush()
    assert len(rows) == sum(plan)
    print("Transferred", sum(r[-1] for r in rows), "bytes in", round(duration, 2), "seconds")
    for name, sample in [
        ("all", rows),
        ("dynamic", [r for r in rows if r[0] != "media"]),
        ("burst", [r for r in rows if r[1]]),
        ("regular", [r for r in rows if not r[1]]),
        ("images", [r for r in rows if r[0] == "media"]),
    ]:
        print(
            name,
            len(sample),
            "p95 arrival/service/elapsed ms",
            [percent([r[i] for r in sample]) for i in [2, 3, 4]],
            "p99 arrival/service/elapsed ms",
            [percent([r[i] for r in sample], 0.99) for i in (2, 3, 4)],
            "sent within 100ms",
            sum(r[2] < 100 for r in sample),
        )
    if profile == "paired-full":
        validate(rows, duration)
        print("Full split reader schedule and latency OK, includes SSH transport")
    else:
        print("Diagnostic includes SSH transport. It does not replace the full trial.")


def main():
    if (
        not __debug__
        or os.environ.get("ECON_TEST_RUN")
        or Path.cwd() != BASE
        or sys.argv[1:] not in ([], ["--full"])
    ):
        raise SystemExit("Start the diagnostic from a clean checkout root with port 4281 unused")
    script = (BASE / "tests/load/mixed.py").read_text()
    host = "EXPECTED_BUILD=" + sha256(package(True)).hexdigest() + "\n" + PRIVATE + SETUP
    profile = "paired-full" if sys.argv[1:] else "paired"
    budget = 1250 if profile == "paired-full" else 300
    host += f"timeout {budget} python3 -IuB -c " + shlex.quote(script) + " " + profile + "\n"
    host += """
for service in site gateway db; do
 id=$(site/ops/compose.sh ps -q "$service")
 [[ $(docker inspect --format '{{.State.Running}}/{{.State.OOMKilled}}/{{.RestartCount}}' "$id") = true/false/0 ]] || exit 99
done
echo "No service restart or OOM"
"""
    argv = private_argv(host)
    argv[1:1] = ["-o", "ExitOnForwardFailure=yes", "-L", "127.0.0.1:4281:127.0.0.1:4281"]
    with subprocess.Popen(
        argv, cwd=BASE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as tunnel:
        monitor = None
        try:
            for line in tunnel.stdout:
                if line.startswith(PROFILE):
                    photo = json.loads(line[len(PROFILE) :])
                    if set(photo) != {"url", "thumb"} or not all(
                        re.fullmatch(VAULT, value) for value in photo.values()
                    ):
                        raise RuntimeError("Unexpected disposable image")
                    break
                print(line, end="", flush=True)
            else:
                raise RuntimeError("No disposable test host")

            def progress():
                for line in tunnel.stdout:
                    print(line, end="", flush=True)

            monitor = threading.Thread(target=progress)
            monitor.start()
            readers(tunnel, photo, profile)
        finally:
            tunnel.stdin.close()
            if monitor is not None:
                monitor.join()
            if tunnel.wait() != 0:
                raise RuntimeError("Disposable server test failed")


if __name__ == "__main__":
    main()
