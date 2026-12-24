"""Compare isolated search pages under the projected reader with a direct substring scan."""

import argparse
import json
import os
import sys
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from urllib.parse import quote
from xml.etree.ElementTree import ParseError

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tests/archive"), str(BASE / "infra/vultr")]
from https_trial import (
    container,
    dedicated_reader,
    mount,
    require,
    restored,
    run,
    volume,
)
from target import TransferError
from verify_lists import FEED_SQL, feed_problem, verify_feed
from verify_search import cases, references, search_path, verify_page


def projected(env, paths):
    require(env.get("ECON_INTEGRATION_TEST") == "disposable" and paths, "Need the scratch project")
    socket = "econmingle-check-" + env["ECON_TEST_RUN"] + "_db_sock"
    args = [
        "docker",
        "run",
        "--rm",
        "-i",
        *container("none", "33:33"),
        *volume(socket, "/var/run/postgresql"),
        *mount(BASE / ".local/dev/build/debug/public_reader", "/reader"),
        "--entrypoint",
        "/reader",
        "postgres:17-bookworm",
        "--isolated-proof",
    ]
    data = b"".join(json.dumps({"path": path}).encode() + b"\n" for path in paths)
    lines = run(args, env, data=data, timeout=180).splitlines()
    require(len(lines) == len(paths), "Incomplete projected search")
    return [json.loads(line) for line in lines]


def feed_entries(keys, rows, ledger):
    for i, (q, section) in enumerate(keys):
        if section or any(c in q for c in ("/", "\\")):
            continue
        expected = [ledger[j] for j in rows[i] if ledger[j] is not None][:50]
        if not expected:
            continue
        for atom in (False, True):
            yield (
                "/search/" + quote(q, safe="") + "/feed/" + ("atom/" if atom else "rss2/"),
                atom,
                expected,
            )


def check_feeds(env, sql, rows):
    ledger = {}
    for line in sql(FEED_SQL).splitlines():
        kind, ident, path, author, title, stamp, replies, removed = json.loads(line)
        require(kind == "delivery" and ident not in ledger, "Duplicate or unexpected feed entry")
        ledger[ident] = None if removed else (ident, path, author, title, stamp, replies)
    probes = list(feed_entries(cases(), rows, ledger))
    require(
        len(probes) >= 4 and any(len(group) == 50 for _, _, group in probes),
        "Need complete search feeds",
    )
    for n in range(0, len(probes), 4):
        chunk = probes[n : n + 4]
        replies = projected(env, [path for path, _, _ in chunk])
        for (path, atom, expected), reply in zip(chunk, replies, strict=True):
            h = reply["headers"]
            mime = "application/atom+xml" if atom else "application/rss+xml"
            require(
                reply["status"] == 200
                and h.get("content-type", "").startswith(mime)
                and h.get("cloudflare-cdn-cache-control") == "no-store"
                and not {"set-cookie", "location"} & set(h),
                "Search feed response mismatch",
            )
            try:
                verify_feed(reply["text"].encode(), path, atom, expected)
            except (ParseError, ValueError, AttributeError, TypeError) as error:
                raise TransferError(
                    f"Projected search feed mismatch in batch {n}: {feed_problem(error)}"
                ) from None
    print(len(probes), "projected search feeds matched, including titles, links, authors and counts")


def trial(label):
    with restored(label) as (env, sql, _):
        epoch, rows = references(SimpleNamespace(sql=sql))
        require(
            any(len(items) > 10 for items in rows.values())
            and any(not items for items in rows.values()),
            "Need both pagination and no results",
        )
        dedicated_reader(env, sql)
        entries = []
        for i, (q, section) in enumerate(cases()):
            items = rows[i]
            for page in sorted({1, max(1, (len(items) + 9) // 10)}):
                for amp in [False, True]:
                    path = search_path(q, section, page)
                    entries.append((i, path, items, page, amp, len(q)))
        # Start with a rare short term. A full scan can hit the role timeout
        # on a single page, even if a very common term returns instantly.
        entries.sort(key=lambda row: (row[5] > 2, len(row[2]), row[0]))
        started = monotonic()
        done = 0
        splits = [entries[:1]] + [entries[i : i + 8] for i in range(1, len(entries), 8)]
        for group in splits:
            paths = [path + ("&amp=1" if amp else "") for _, path, _, _, amp, _ in group]
            replies = projected(env, paths)
            for (i, path, items, page, amp, _), reply in zip(group, replies, strict=True):
                try:
                    h = reply["headers"]
                    assert h.get("cloudflare-cdn-cache-control") == "no-store"
                    assert not {"set-cookie", "location"} & set(h)
                    assert reply["size"] <= 2_000_000
                    verify_page(path, items, page, amp, reply["status"], reply["text"].encode())
                except (AssertionError, KeyError) as error:
                    raise TransferError(
                        f"Projected search mismatch in case {i}, page {page}, AMP {amp}, "
                        f"status {reply.get('status')} after {monotonic() - started:.2f}s"
                    ) from error
                done += 1
            if done == 1 or done % 32 == 1 or done == len(entries):
                print(
                    done,
                    "of",
                    len(entries),
                    "projected pages matched in",
                    round(monotonic() - started, 2),
                    "s",
                    flush=True,
                )
        check_feeds(env, sql, rows)
        require(sql("SELECT epoch FROM reader_freshness") == epoch, "Published snapshot changed")
        print(
            len(rows),
            "term and category combinations. Order, canonical, AMP, noindex and pagination OK.",
        )


if __name__ == "__main__":
    if not __debug__ or os.geteuid() == 0 or os.environ.get("ECON_TEST_RUN"):
        sys.exit("Run separately as a normal user")
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", required=True, metavar="DUMP")
    try:
        trial(parser.parse_args().offline)
    except TransferError as error:
        sys.exit(str(error))
