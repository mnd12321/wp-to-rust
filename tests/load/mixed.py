"""Run via infra/vultr/measure.py only. No command-line host, ports or source data."""

import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from time import monotonic
from typing import NamedTuple

# The program runs on stdin. Do not invoke a host crash reporter on a failed assertion.
sys.excepthook = sys.__excepthook__
ROOT = Path.cwd()
sys.path[:0] = [str(ROOT / "tests/dev"), str(ROOT / "tools/transfer")]
from http_check import check, req, upload
from target import Target

# Same synthetic inventory for the in-VM run and the independent sender.
FULL_SIZE = (10403, 56800)


def setup(t, stories, comments):
    assert t.sql("SELECT count(*) FROM articles") == "0" and t.sql("SELECT count(*) FROM media") == "0"
    photo = upload(pattern(0), name="sample0.png")
    asset = int(photo["id"])
    t.sql(f"""BEGIN;
    SET LOCAL statement_timeout='100s';
    INSERT INTO articles(id,live_path,published_at)
      SELECT i,'/car/fixture-'||i||'/',now()-i*interval '7 hours'
      FROM generate_series(1,{stories}) AS i;
    WITH blocks AS (
     SELECT jsonb_agg(CASE WHEN j IN (5,10,15,20) THEN
       jsonb_build_object('kind','image','asset',{asset},'alt','편집 시험','caption','독립 자료 '||j)
       ELSE jsonb_build_object('kind','paragraph','html',repeat('비공개 성능 시험에 쓰는 합성 기사입니다. 편집자가 작업하는 동안 일반 화면의 표시 시간을 확인합니다. ',2)||j) END ORDER BY j) AS body
       FROM generate_series(1,23) AS j)
    INSERT INTO versions(article_id,rev,saved_at,doc,action)
      SELECT id,1,published_at,jsonb_build_object('title','속도 시험 '||id,'author','담당기자 '||(id%11),
      'category','car','categories',jsonb_build_array('car'),'slug','fixture-'||id,
      'tags',jsonb_build_array('market'||(id%100),'theme'||(id%300),'key'||id),
      'featured',{asset},'blocks',body),'import' FROM articles CROSS JOIN blocks;
    INSERT INTO paths SELECT live_path,id,true FROM articles;
    UPDATE articles SET head=1,live=1;
    INSERT INTO reader_comments(id,article_id,author,content,posted,status)
     SELECT i,((i-1)%{stories})+1,'시험 독자','댓글 확인 '||i,now()-i*interval '1 hour','approved'
     FROM generate_series(1,{comments}) AS i;
    COMMIT; ANALYZE;""")
    assert int(t.sql("SELECT count(*) FROM published")) == stories
    assert int(t.sql("SELECT count(*) FROM reader_comments WHERE status='approved'")) == comments
    return photo


def pattern(seed):
    # A deterministic, moderately compressible 1500 px editor fixture.
    def chunk(label, data):
        return struct.pack(">I", len(data)) + label + data + struct.pack(">I", zlib.crc32(label + data))

    w, h = 1500, 900
    rng = random.Random(513 + seed)
    rows = [b"\0" + rng.randbytes(w * 3) for _ in range(180)]
    body = b"".join(row for row in rows for _ in range(5))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(body, 1))
        + chunk(b"IEND", b"")
    )


def percent(samples, f=0.95):
    return round(sorted(samples)[max(0, math.ceil(len(samples) * f) - 1)], 2) if samples else None


class Timing(NamedTuple):
    """Monotonic moments only. No per-request URL, body or headers are kept."""

    kind: str
    burst: bool
    due: float
    awake: float
    admitted: float
    start: float
    headers: float
    end: float
    nbytes: int


def diagnose(samples):
    # Do this after the last request. The original end-to-end and arrival
    # limits are evaluated separately and include every slow observation.
    known = {"media", "tag", "article", "amp", "comment", "index", "search", "feed", "sitemap", "desk"}
    groups = defaultdict(list)
    for r in samples:
        timeline = r[2:8]
        if (
            not all(math.isfinite(t) for t in timeline)
            or tuple(sorted(timeline)) != timeline
            or r.nbytes <= 0
            or r.kind not in known
        ):
            raise ValueError("Invalid timing sample")
        for key in [
            "all",
            "media" if r.kind == "media" else "dynamic",
            "burst" if r.burst else "regular",
        ]:
            groups[key].append(r)
    stages = ["producer", "backpressure", "executor", "headers", "body"]
    report = {}
    for key, rows in groups.items():
        delays = [[(b - a) * 1000 for a, b in zip(r[2:7], r[3:8], strict=True)] for r in rows]
        # Count which wait was largest on the *same* late request. Stage
        # percentiles cover different requests, so they cannot be added.
        primary = Counter()
        for r, ds in zip(rows, delays, strict=True):
            if (r.start - r.due) * 1000 >= 100:
                primary[stages[max(range(3), key=ds.__getitem__)]] += 1
        report[key] = {
            "records": len(rows),
            "late": sum(primary.values()),
            "lateMain": dict(primary),
            "bytes": sum(r.nbytes for r in rows),
            "p95Ms": dict(zip(stages, map(percent, zip(*delays)), strict=True)),
        }
    return report


def periods(samples, plan, begin):
    """Split by scheduled time, counting actual starts independently."""
    if len(samples) != sum(plan):
        raise ValueError("Incomplete timetable")

    def stats(group):
        return [
            len(group),
            percent([(r.end - r.start) * 1000 for r in group]),
            percent([(r.end - r.due) * 1000 for r in group]),
        ]

    phases = []
    recovery = 0
    for t, rate in enumerate(plan):
        if rate > 35:
            recovery = t + 31
            phase = "burst"
        else:
            phase = "recovery" if t < recovery else "base"
        if not phases or phases[-1][0] != phase:
            phases.append((phase, t))
    report = []
    for i, (phase, left) in enumerate(phases):
        right = phases[i + 1][1] if i + 1 < len(phases) else len(plan)
        wanted = [r for r in samples if begin + left <= r.due < begin + right]
        if len(wanted) != sum(plan[left:right]):
            raise ValueError("Wrong period coverage")
        report.append(
            {
                "phase": phase,
                "start": left,
                "stop": right,
                "due": len(wanted),
                "started": sum(begin + left <= r.start < begin + right for r in samples),
                "late": sum(r.start - r.due >= 0.1 for r in wanted),
                "bodyBytes": sum(r.nbytes for r in wanted),
                "dynamic": stats([r for r in wanted if r.kind != "media"]),
                "media": stats([r for r in wanted if r.kind == "media"]),
            }
        )
    return report


def breakdown(samples, plan, begin):
    print("Reader stages", json.dumps(diagnose(samples), sort_keys=True), flush=True)
    for row in periods(samples, plan, begin):
        print("Period [n,service,elapsed p95 ms]", json.dumps(row), flush=True)


SERVICES = ("site", "gateway", "db")


def usage_us(data):
    values = [
        row.removeprefix("usage_usec ") for row in data.splitlines() if row.startswith("usage_usec ")
    ]
    if len(values) != 1 or not re.fullmatch("[0-9]+", values[0]):
        raise ValueError("Missing or invalid cgroup CPU counter")
    return int(values[0])


def group_paths(ident):
    if not re.fullmatch("[a-f0-9]{64}", ident):
        raise ValueError("Unexpected temporary service ID")
    base = Path("/sys/fs/cgroup")
    return [
        base / "system.slice" / f"docker-{ident}.scope" / "cpu.stat",
        base / "docker" / ident / "cpu.stat",
    ]


def private_groups():
    if (
        os.environ.get("ECON_INTEGRATION_TEST") != "disposable"
        or os.environ.get("ECON_LOOP_PORT") != "4281"
        or not Path("/sys/fs/cgroup/cgroup.controllers").is_file()
    ):
        return {}
    try:
        found = {}
        for key in SERVICES:
            ident = subprocess.check_output(
                ["site/ops/compose.sh", "ps", "-q", key],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=10,
            ).strip()
            found[key] = next(p for p in group_paths(ident) if p.is_file())
        return found
    except (StopIteration, ValueError, OSError, subprocess.SubprocessError):
        # Not all test hosts expose cgroup v2. Do not infer zero CPU usage.
        return {}


def counters(paths):
    try:
        return {k: usage_us(p.read_text()) for k, p in paths.items()}
    except (OSError, ValueError):
        return {}


def seconds_spent(before, after):
    if not before or not after or not set(SERVICES) == before.keys() == after.keys():
        return None
    if any(after[k] < before[k] for k in SERVICES):
        return None
    return {k: round((after[k] - before[k]) / 1e6, 3) for k in SERVICES}


def resource():
    memory = Path("/proc/meminfo")
    if not memory.is_file():
        return None
    fields = dict(
        (k.strip(":"), int(v)) for k, v, *_ in [l.split() for l in memory.read_text().splitlines()]
    )
    disk = shutil.disk_usage(ROOT)
    return [
        round(100 * fields["MemAvailable"] / fields["MemTotal"], 1),
        round(100 * disk.free / disk.total, 1),
    ]


def cpu():
    path = Path("/proc/stat")
    if not path.is_file():
        return None
    return list(map(int, path.read_text().splitlines()[0].split()[1:9]))


def address(n, stories, photo):
    k = (n * 37) % 100
    ident = ((n * 3) % 12) + 1 if n % 5 else ((n * 211) % stories) + 1
    addr = "/car/fixture-" + str(ident) + "/"
    if k < 30:
        kind, p = "media", photo["thumb"] if n % 3 else photo["url"]
    elif k < 52:
        kind, p = "tag", f"/tag/market{(n // 5) % 100}/"
    elif k < 69:
        kind, p = "article", addr
    elif k < 77:
        kind, p = "amp", addr + "?amp=1"
    elif k < 82:
        kind, p = "comment", addr + "comment-page-1/"
    elif k < 90:
        kind, p = "index", "/category/car/" if n % 2 else "/"
    elif k < 94:
        kind, p = "search", f"/?s=market{n % 100}"
    elif k < 97:
        kind, p = "feed", ("/feed/", "/feed/atom/", "/feed/csfeed/")[n % 3]
    elif k < 99:
        kind, p = "sitemap", ("/news-sitemap.xml" if n % 2 else "/post-sitemap1.xml")
    else:
        kind, p = "desk", "/api/articles?status=published&page=1"
    return kind, p


def schedule(profile):
    # One fixed rate plan for both co-located and SSH-forwarded readers.
    if profile == "sample":
        seconds, intervals, edits, high = 18, [(6, 8)], [(3, 3)], 70
    elif profile in ("probe", "paired"):
        seconds, intervals, edits, high = 45, [(34, 38)], [(30, 31)], 190
    elif profile in ("full", "paired-full"):
        seconds, intervals, edits, high = (
            900,
            [(210, 220), (445, 455), (690, 700)],
            [(30, 31), (207, 208), (447, 448), (688, 689), (827, 828)],
            190,
        )
    else:
        raise ValueError("Unknown synthetic profile")
    return [high if any(a <= sec < b for a, b in intervals) else 35 for sec in range(seconds)], edits


def main():
    assert __debug__ and len(sys.argv) == 2
    plan, edit_at = schedule(sys.argv[1])
    seconds = len(plan)
    peer = sys.argv[1] in ("paired", "paired-full")
    probe = sys.argv[1] in ("probe", "paired")
    full = sys.argv[1] != "sample"
    assert os.environ["ECON_LOOP_PORT"] == "4281" and os.environ["ECON_INTEGRATION_TEST"] == "disposable"
    t = Target("disposable")
    assert (
        subprocess.check_output(["site/ops/compose.sh", "port", "gateway", "4280"], text=True).strip()
        == "127.0.0.1:4281"
    )
    assert not full or (
        ROOT.parent == Path("/opt/econ-rust/releases")
        and Path("/opt/econ-rust/.dev-identity").read_text().strip() == "econ-rust-private-v1"
    )
    safety = resource()
    assert not full or min(safety) >= 30
    stories, comments = FULL_SIZE if full else (500, 2800)
    print("Seeding synthetic project", stories, comments, flush=True)
    photo = setup(t, stories, comments)
    print("Seeded", stories, comments, "resource %", resource(), flush=True)
    if probe:
        for addr in [
            "/api/articles?status=published&page=1",
            "/feed/",
            "/feed/atom/",
            "/feed/csfeed/",
            "/tag/market1/",
            "/?s=market23",
            "/post-sitemap1.xml",
            "/car/fixture-8/",
            "/news-sitemap.xml",
        ]:
            started = monotonic()
            check("GET", addr, headers={})
            print("Single", addr, round((monotonic() - started) * 1000, 1), flush=True)
    workers = threading.local()
    samples = defaultdict(list)
    flags = Counter()
    arrivals = []
    tasks = []
    resources = []
    gate = threading.BoundedSemaphore(32)
    stop = threading.Event()
    lock = threading.Lock()

    timings = []

    def load(n, burst, due, awake, admitted):
        tick = monotonic()
        kind, p = address(n, stories, photo)
        try:
            if not hasattr(workers, "socket"):
                workers.socket = HTTPConnection("127.0.0.1", 4281, timeout=8)
            c = workers.socket
            c.request("GET", p)
            response = c.getresponse()
            headers = monotonic()
            data = response.read()
            finished = monotonic()
            elapsed = (finished - tick) * 1000
            assert (
                response.status == 200 and data and "no-store" in response.getheader("cache-control", "")
            )
            status = response.getheader("x-reader-cache", "other")
            if probe and (elapsed > 500 or kind == "desk"):
                print("Service ms", kind, n, round(elapsed), flush=True)
            with lock:
                samples["all"].append(elapsed)
                samples[kind].append(elapsed)
                samples["burst" if burst else "normal"].append(elapsed)
                if kind != "media":
                    samples["dynamic"].append(elapsed)
                    samples["dynamicElapsed"].append((finished - due) * 1000)
                    samples["dynamicBurst" if burst else "dynamicNormal"].append(elapsed)
                timings.append(
                    Timing(kind, burst, due, awake, admitted, tick, headers, finished, len(data))
                )
                flags[status] += 1
                arrivals.append((tick - due) * 1000)
        except Exception:
            stop.set()
            print(
                "Unexpected response",
                kind,
                n,
                response.status if "response" in locals() else "transport",
                "generation" if "data" in locals() and "최신 발행본".encode() in data else "other",
                flush=True,
            )
            raise
        finally:
            gate.release()

    def editing(i):
        try:
            started = monotonic()
            photos = [upload(pattern(i * 6 + j + 1), name=f"news-{i}-{j}.png") for j in range(6)]
            draft = dict(
                title="작성 중 " + str(i),
                author="편집 담당",
                category="car",
                tags=["market1"],
                slug=f"new-{i}",
                featured=photos[0]["id"],
                blocks=[dict(kind="paragraph", html="모의 발행")]
                + [dict(kind="image", asset=p["id"], alt="설명") for p in photos],
            )
            article = check("POST", "/api/articles", req(draft))
            public = dict(draft, title=f"발행확인-{i}-완료")
            tick = monotonic()
            live = check("POST", "/api/articles", req(public, "publish", article))
            path = live["livePath"]
            for target in [path, path + "?amp=1", "/", "/category/car/", "/feed/", "/news-sitemap.xml"]:
                assert public["title"].encode() in check("GET", target, headers={}), (
                    "reflection",
                    target,
                )
            now = monotonic()
            with lock:
                samples["editorMs"].append((now - started) * 1000)
                samples["publicationMs"].append((now - tick) * 1000)
        except Exception:
            stop.set()
            raise

    def trace():
        while not stop.wait(1.5):
            q = t.sql("""SELECT CASE WHEN query LIKE '%FROM desk_items%' THEN 'desk'
              WHEN query LIKE '%WITH anchor%' THEN 'related'
              WHEN query LIKE '%visible_comments%' THEN 'comments'
              WHEN query LIKE '%FROM public_index%' THEN 'index'
              WHEN query LIKE '%FROM sitemap%' THEN 'sitemap'
              WHEN query LIKE '%FROM reader_freshness%' THEN 'stamp'
              ELSE 'other' END,
              coalesce(wait_event_type,'CPU'),count(*),round(max(extract(epoch from clock_timestamp()-query_start))::numeric,2)
              FROM pg_stat_activity WHERE datname='econdev' AND state='active' AND pid<>pg_backend_pid()
              GROUP BY 1,2""")
            with lock:
                print(
                    "DB sample",
                    round(monotonic() - begin, 2),
                    resource(),
                    q.replace("\n", ","),
                    len(samples["all"]),
                    percent(samples["dynamic"]),
                    flush=True,
                )

    paths = private_groups()
    if peer:
        print("Synthetic reader ready", json.dumps({k: photo[k] for k in ("url", "thumb")}), flush=True)
        assert sys.stdin.readline() == "start\n"
    begin = monotonic()
    starting = last_counts = counters(paths)
    worker_start = time.process_time()
    if probe:
        threading.Thread(target=trace, daemon=True).start()
    count = 0
    prior = cpu()
    pressure = []
    dynamic_start = lag_start = pressure_start = 0
    with (
        ThreadPoolExecutor(max_workers=22) as reading,
        ThreadPoolExecutor(max_workers=2) as editing_pool,
    ):
        for sec in range(seconds):
            if stop.is_set():
                break
            now = cpu()
            if prior and now:
                delta = [b - a for a, b in zip(prior, now)]
                total = max(1, sum(delta))
                pressure.append(
                    (
                        round(100 * (total - delta[3] - delta[4] - delta[7]) / total, 1),
                        round(100 * delta[4] / total, 1),
                        round(100 * delta[7] / total, 1),
                    )
                )
            prior = now
            if sec % 5 == 0:
                r = resource()
                if r:
                    resources.append(r)
                    if full and min(r) < 20:
                        raise RuntimeError("VM reserve floor reached")
            if sec % 30 == 0 or (sec and plan[sec] != plan[sec - 1]):
                with lock:
                    print(
                        "At",
                        sec,
                        *(
                            (
                                "seconds, split reader, finished publications",
                                len(samples["publicationMs"]),
                            )
                            if peer
                            else (
                                "seconds, completed",
                                len(samples["all"]),
                                "dynamic p95 ms",
                                percent(samples["dynamic"]),
                                "interval p95 service/elapsed/arrival ms",
                                percent(samples["dynamic"][dynamic_start:]),
                                percent(samples["dynamicElapsed"][dynamic_start:]),
                                percent(arrivals[lag_start:]),
                            )
                        ),
                        "peak steal %",
                        max((v[2] for v in pressure[pressure_start:]), default=0),
                        flush=True,
                    )
                    dynamic_start = len(samples["dynamic"])
                    lag_start = len(arrivals)
                    pressure_start = len(pressure)
                if sec and paths:
                    current = counters(paths)
                    print(
                        "Service CPU seconds until", sec, seconds_spent(last_counts, current), flush=True
                    )
                    last_counts = current
            for i, s in enumerate(v for pair in edit_at for v in pair):
                if s == sec:
                    tasks.append(editing_pool.submit(editing, i))
            if peer:
                time.sleep(max(0, begin + sec + 1 - monotonic()))
                continue
            rate = plan[sec]
            burst = rate > 35
            for j in range(rate):
                due = begin + sec + j / rate
                delay = due - monotonic()
                if delay > 0:
                    time.sleep(delay)
                if stop.is_set():
                    break
                awake = monotonic()
                if not gate.acquire(timeout=2):
                    raise RuntimeError("Private queue saturated")
                tasks.append(reading.submit(load, count, burst, due, awake, monotonic()))
                count += 1
        for task in tasks:
            task.result()
    stop.set()
    if peer:
        assert sys.stdin.readline() == "done\n"
    else:
        assert count == sum(plan), "unexpectedly incomplete run"
    duration = monotonic() - begin
    print(
        "Total service CPU seconds",
        seconds_spent(starting, counters(paths)),
        "driver",
        round(time.process_time() - worker_start, 3),
        flush=True,
    )
    assert len(samples["all"]) == count and len(samples["publicationMs"]) == len(edit_at) * 2
    info = check("GET", "/api/operations")
    reserve = [min(x) for x in zip(*resources)] if resources else []
    outcome = {key: [len(v), percent(v), percent(v, 0.99)] for key, v in samples.items()}
    print("Counts, p95 and p99 ms", json.dumps(outcome, sort_keys=True), flush=True)
    print(
        "Cache",
        dict(flags),
        "reserve %",
        reserve,
        "arrival lag p95 ms",
        percent(arrivals),
        "seconds",
        round(duration, 2),
        "fenced",
        info["cache"]["fenced"],
        "publication max ms",
        round(max(samples["publicationMs"]), 1),
        "responses",
        info["responses"],
        flush=True,
    )
    if timings:
        assert len(timings) == count
        breakdown(timings, plan, begin)
    if pressure:
        print(
            "Host busy, IO wait and steal % [p95,max]",
            [[percent(v), max(v)] for v in zip(*pressure)],
            flush=True,
        )
    assert info["responses"]["errors"] == 0 and info["failedJobs"] == 0, "response or publication error"
    print("Internal groups", json.dumps(info["groups"], sort_keys=True), flush=True)
    if peer:
        assert info["responses"]["total"] >= sum(plan), "remote reads incomplete"
    else:
        assert percent(samples["dynamic"]) <= 300, "dynamic read p95 above 300ms"
    assert max(samples["publicationMs"]) < 60000, "new article not visible in 60s"
    assert not full or min(reserve) >= 25, "memory or disk below 25%"
    if peer:
        print("Private server diagnostic complete")
        return
    assert duration < seconds + 5, "total runtime exceeded budget"
    assert not full or percent(arrivals) < 100, "arrival lag p95 above 100ms"
    print("Private mixed request and editing rehearsal OK", flush=True)


if __name__ == "__main__":
    main()
