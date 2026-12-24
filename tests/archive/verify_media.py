"""Bounded readback of staged uploads over the SSH loopback, never a public host.

Conditional reads exercise every article and historical alias. Also check
HEAD + Range on a stable subset. Validate complete bytes with storage_audit.py.
"""

import argparse
import fcntl
import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/transfer"))
from catalog import encode_route
from increment_evidence import uploads
from ingest import TYPES, recognized, wire_name
from publication import ARCHIVE, require
from snapshot_diff import STAMP, date
from target import TransferError, checked_catalog, private_argv

WORKERS = 4
local = threading.local()


def revision():
    result = subprocess.run(private_argv("readlink -e current"), capture_output=True, timeout=20)
    require(
        not result.returncode
        and re.fullmatch(rb"/opt/econ-rust/releases/[a-f0-9]{12}\.[A-Za-z0-9]+\n", result.stdout),
        "Unrecognized private build",
    )
    return result.stdout.strip()


def run_check(item):
    wire, tag, mime, size, sample, ticket = item

    def request(method, code, headers):
        elapsed = time.monotonic() - local.previous
        if elapsed < local.period:
            time.sleep(local.period - elapsed)
        local.previous = time.monotonic()
        local.client.request(method, wire, headers=headers)
        response = local.client.getresponse()
        head = response.headers
        require(
            response.status == code
            and "noindex" in head.get("x-robots-tag", "")
            and "no-store" in head.get("cache-control", "")
            and head.get("etag") == tag
            and head.get("accept-ranges") == "bytes",
            f"Unexpected {method} response {response.status} for receipt {ticket.hex()[:12]}",
        )
        return head, response.read(65)

    for retry in range(3):
        try:
            require(not request("GET", 304, {"If-None-Match": tag})[1], "Body in conditional response")
            if sample:
                head, body = request("HEAD", 200, {})
                require(
                    not body
                    and head.get("content-type") == mime
                    and head.get("content-length") == str(size),
                    "HEAD drift",
                )
                n = min(size, 64)
                head, body = request("GET", 206, {"Range": "bytes=0-63", "If-Range": tag})
                require(
                    head.get("content-type") == mime
                    and head.get("content-range") == f"bytes 0-{n - 1}/{size}"
                    and head.get("content-length") == str(n)
                    and len(body) == n
                    and recognized(body, mime),
                    "Range drift",
                )
            return ticket, int(sample)
        except (OSError, HTTPException):
            local.client.close()
            if retry == 2:
                raise TransferError("Private HTTP transport unavailable") from None
            time.sleep(2**retry)


def worker(rate):
    local.client = HTTPConnection("127.0.0.1", 4280, timeout=15)
    local.previous = 0
    local.period = WORKERS / rate


def rows(source, phase):
    # End the read transaction before making requests. Image import may continue.
    query = """SELECT p.id,p.filename,p.wire,f.ext,f.bytes,f.digest,g.bytes,g.sha
    FROM paths p JOIN src.files f USING(id) LEFT JOIN progress g ON g.id=p.id AND g.committed=1
    WHERE f.ext<>'svg' AND f.bytes>0 AND (?<>'essential' OR p.rank<10)
     AND (?<>'staged' OR g.id IS NOT NULL) ORDER BY p.id"""
    result = source.execute(query, (phase, phase)).fetchall()
    require(result and all(r[7] is not None for r in result), "Phase has incomplete receipts")
    if phase == "all":
        require(
            len(result)
            == source.execute("SELECT count(*) FROM src.files WHERE bytes>0 AND ext<>'svg'").fetchone()[
                0
            ],
            "Inventory missing",
        )
    return result


def supplemental_rows(records):
    result = []
    seen = set()
    for r in records:
        name = wire_name(r.path)
        key, wire = encode_route(name)
        ext = name.rsplit(".", 1)[-1].lower()
        require(
            r.fingerprint == key.hex()
            and key not in seen
            and wire == r.path
            and TYPES.get(ext) == r.mime
            and type(r.size) is int
            and r.size > 0
            and re.fullmatch(r"[0-9a-f]{64}", r.digest),
            "Invalid supplemental receipt",
        )
        digest = bytes.fromhex(r.digest)
        result.append((key, name, wire, ext, r.size, digest, r.size, digest))
        seen.add(key)
    require(result, "No additional images")
    return result


def prepare(row, release, *, force_sample=False):
    key, name, wire, ext, n, known, actual, sha = row
    require(
        encode_route(name) == (key, wire)
        and actual == n
        and n > 0
        and ext == name.rsplit(".", 1)[-1].lower()
        and ext in TYPES
        and isinstance(sha, bytes)
        and len(sha) == 32
        and known in (None, sha),
        "Changed upload receipt",
    )
    sample = force_sample or key[0] == 0
    ticket = hashlib.sha256(
        b"private-url-1\0" + release + b"\0" + wire.encode() + b"\0" + sha + n.to_bytes(8, "big")
    ).digest()
    return wire, '"' + sha.hex() + '"', TYPES[ext], n, sample, ticket


def run(opts):
    start = time.monotonic()
    mark = revision()
    source = ARCHIVE / "image-plan.sqlite"
    require(source.resolve() == source and source.is_file(), "Missing image plan")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=120)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS src", (checked_catalog()[0].as_uri() + "?mode=ro&immutable=1",))
        batch = rows(db, opts.phase)
    supplemental = 0
    if opts.increment:
        date(opts.increment, STAMP)
        added = supplemental_rows(uploads(ARCHIVE / "increments" / opts.increment))
        supplemental = len(added)
        batch = added + batch
    if opts.limit:
        batch = batch[: opts.limit]
    store = ARCHIVE / "private-url-checks.sqlite"
    require(store.resolve() == store and not store.is_symlink(), "Invalid local audit path")
    with closing(sqlite3.connect(store, timeout=30)) as cache:
        cache.execute("PRAGMA trusted_schema=OFF")
        cache.execute(
            "CREATE TABLE IF NOT EXISTS passed(ticket BLOB PRIMARY KEY, sampled INTEGER NOT NULL) WITHOUT ROWID"
        )
        checked = (
            dict(cache.execute("SELECT ticket,sampled FROM passed").fetchall()) if opts.resume else {}
        )
        expected = len(batch)
        new = reused = sampled = 0
        print("Checking", expected, "image paths, phase", opts.phase, "limit", opts.limit, flush=True)
        with ThreadPoolExecutor(WORKERS, initializer=worker, initargs=(opts.rate,)) as pool:
            for offset in range(0, expected, 1000):
                pending = []
                for i, record in enumerate(batch[offset : offset + 1000], offset):
                    item = prepare(record, mark, force_sample=i < supplemental)
                    if checked.get(item[-1]) == int(item[-2]):
                        reused += 1
                        sampled += int(item[-2])
                    else:
                        pending.append(item)
                if pending:
                    receipts = list(pool.map(run_check, pending))
                    if (offset // 1000) % 10 == 0:
                        require(revision() == mark, "Release changed")
                    with cache:
                        cache.executemany("INSERT OR REPLACE INTO passed VALUES(?,?)", receipts)
                    new += len(receipts)
                    sampled += sum(r[1] for r in receipts)
                if (new + reused) % 5000 == 0:
                    print(
                        "Verified",
                        new + reused,
                        "of",
                        expected,
                        "paths in",
                        round(time.monotonic() - start),
                        "s",
                        flush=True,
                    )
        require(revision() == mark and new + reused == expected, "Release or count changed")
        print(
            "Matched",
            expected,
            "image paths, new",
            new,
            "same-release receipts",
            reused,
            "HEAD and Range",
            sampled,
            flush=True,
        )


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cli.add_argument("--phase", choices=["essential", "staged", "all"], required=True)
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--increment", help="Add the supplemental image ledger and sample all of it")
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--rate", type=int, default=60, help="maximum combined requests per second")
    args = cli.parse_args()
    if args.increment and args.phase != "all":
        cli.error("--increment requires --phase all")
    require(4 <= args.rate <= 100 and args.limit >= 0, "Invalid request budget")
    lock = ARCHIVE / "private-url-checks.lock"
    require(lock.resolve() == lock and not lock.is_symlink(), "Invalid audit lock")
    with lock.open("ab") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)


if __name__ == "__main__":
    try:
        main()
    except TransferError as err:
        raise SystemExit(str(err))
