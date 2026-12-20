"""Check known public paths with historical 404/5xx observations on the private reader only."""

import gzip
import hashlib
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import local
from time import monotonic, sleep
from urllib.parse import quote
from xml.etree import ElementTree as ET

from public_routes import registry
from readership import token
from sitemaps import ORIGIN
from snapshot_diff import STAMP, date, distinct
from snapshot_diff import local as checked
from verify_media import revision

SNAPSHOTS = Path(__file__).resolve().parents[2] / ".local/dev/storage"
OWNER = local()
CLIENTS = []


def need(value):
    if not value:
        raise ValueError("Invalid public replay evidence")


def resolve(data, known, routes):
    keys = sorted(known)
    need(data["identity"] == hashlib.sha256("".join(keys).encode()).hexdigest())
    need(Counter(known.values()) == data["inventory"])
    todo = []
    seen = set()
    counts = Counter()
    for n, amp, missing, server in data["targets"]:
        need(type(n) is int and 0 <= n < len(keys) and type(amp) is bool and (n, amp) not in seen)
        need(
            type(missing) is int
            and type(server) is int
            and min(missing, server) >= 0
            and max(missing, server) > 0
        )
        seen.add((n, amp))
        key = keys[n]
        path = routes[key]
        need(token(path) == key)
        mode = known[key]
        counts[mode, "missing"] += missing
        counts[mode, "server"] += server
        todo.append((mode, quote(path, safe="/%._~-"), amp))
    expected = Counter(
        {
            (mode, name): row.get(name, 0)
            for mode, row in data["matched"].items()
            for name in ("missing", "server")
        }
    )
    need(counts == expected and todo)
    return todo


def canonical(mode, path, amp):
    if mode == "comment_page":
        return re.sub(r"comment-page-[0-9]+/$", "", path)
    if amp or mode in ("article", "author", "info") or path == "/":
        return path
    return None


def visit(item):
    idx, (mode, path, amp) = item
    if not hasattr(OWNER, "conn"):
        OWNER.conn = HTTPConnection("127.0.0.1", 4280, timeout=30)
        CLIENTS.append(OWNER.conn)
    conn = OWNER.conn
    try:
        conn.request("GET", path + ("?amp=1" if amp else ""), headers={"Accept-Encoding": "gzip"})
        res = conn.getresponse()
        raw = res.read(16_000_001)
        assert res.status == 200 and raw and len(raw) <= 16_000_000, "unexpected HTTP response"
        assert "noindex" in res.getheader("x-robots-tag", "") and "no-store" in res.getheader(
            "cache-control", ""
        )
        mime = res.getheader("content-type", "").split(";")[0]
        data = gzip.decompress(raw) if res.getheader("content-encoding") == "gzip" else raw
        if mode.endswith("feed") or mode == "sitemap":
            assert mime in ("application/atom+xml", "application/rss+xml", "application/xml")
            assert ET.fromstring(data).tag.split("}")[-1] in ("urlset", "sitemapindex", "rss", "feed")
        elif mode == "robots":
            assert mime == "text/plain" and re.search(rb"(?im)^disallow:\s*/\s*$", data)
        else:
            assert mime == "text/html" and (b"<html amp" in data) == amp
            expected = canonical(mode, path, amp)
            found = re.findall(rb'<link rel="canonical" href="([^"]+)"', data)
            assert found == ([(ORIGIN + expected).encode()] if expected else [])
            if not expected:
                assert re.search(rb'<meta name="robots" content="[^"]*noindex', data)
                assert f'<link rel="amphtml" href="{ORIGIN}{path}?amp=1">'.encode() in data
        return mode
    except Exception as exc:
        conn.close()
        at = exc.__traceback__.tb_lineno
        raise RuntimeError(
            f"Request {idx} in {mode} AMP {amp} failed at line {at} ({type(exc).__name__})"
        ) from None


def main():
    if not __debug__ or len(sys.argv) != 2:
        sys.exit("Pass only the UTC collection timestamp")
    stamp = sys.argv[1]
    date(stamp, STAMP)
    f = checked(SNAPSHOTS / ("public-reads-" + stamp + ".json"))
    need(f.stat().st_size <= 20_000_000)
    data = json.loads(f.read_bytes(), object_pairs_hook=distinct)
    routes = {}
    jobs = list(enumerate(resolve(data, registry(routes), routes)))
    build = revision()
    print(
        "Rechecking",
        len(jobs),
        "document variants in",
        len(set(item[1] for _, item in jobs)),
        "public paths",
        flush=True,
    )
    totals = Counter()
    start = monotonic()
    try:
        with ThreadPoolExecutor(3) as executor:
            for i in range(0, len(jobs), 20):
                now = monotonic()
                totals.update(executor.map(visit, jobs[i : i + 20]))
                if sum(totals.values()) % 1000 == 0:
                    print(
                        "Matched",
                        sum(totals.values()),
                        round(monotonic() - start),
                        "seconds",
                        flush=True,
                    )
                # Bound background read traffic on a private machine also serving the editor.
                if i + 20 < len(jobs):
                    sleep(max(0, 1 - (monotonic() - now)))
    finally:
        for conn in CLIENTS:
            conn.close()
    need(revision() == build and sum(totals.values()) == len(jobs))
    print(
        len(jobs), "HTTP 200, private headers, canonical/AMP or parsed XML and robots OK", dict(totals)
    )


if __name__ == "__main__":
    main()
