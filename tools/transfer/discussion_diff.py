"""Compare approved public discussion changes without exporting names or bodies again."""

import argparse
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from itertools import chain

from publication import ARCHIVE, require
from snapshot_diff import STAMP, date, rows, valid_id
from target import TransferError


def fingerprint(row):
    """The length prefix separates name and text even if either contains colons."""
    require(
        isinstance(row, dict)
        and row.keys() == {"id", "article", "parent", "published", "author", "content"}
        and valid_id(row["id"])
        and valid_id(row["article"])
        and type(row["parent"]) is int
        and 0 <= row["parent"] < 200_000_000
        and isinstance(row["author"], str)
        and isinstance(row["content"], str),
        "Invalid approved record",
    )
    date(row["published"], "%Y-%m-%dT%H:%M:%SZ")
    fields = [row[k] for k in ("id", "article", "parent", "published")]
    author = row["author"].encode()
    prefix = ":".join(map(str, [*fields, len(author), ""])).encode()
    return sha256(prefix + author + row["content"].encode()).hexdigest()


def ledger(threads, comments, *, digests=False):
    posts = {}
    items = {}
    counts = Counter()
    for row in threads:
        require(
            isinstance(row, dict)
            and row.keys() == {"article", "state", "total"}
            and valid_id(row["article"])
            and row["article"] not in posts
            and row["state"] in ("open", "closed")
            and type(row["total"]) is int
            and row["total"] >= 0,
            "Invalid or repeated thread",
        )
        posts[row["article"]] = row
    require(posts, "Empty thread snapshot")
    for row in comments:
        if digests:
            require(
                isinstance(row, dict)
                and row.keys() == {"id", "article", "digest"}
                and valid_id(row["id"])
                and valid_id(row["article"])
                and isinstance(row["digest"], str)
                and re.fullmatch("[a-f0-9]{64}", row["digest"]),
                "Invalid public fingerprint",
            )
            code = row["digest"]
        else:
            code = fingerprint(row)
        require(row["id"] not in items and row["article"] in posts, "Inconsistent item ownership")
        items[row["id"]] = (row["article"], code)
        counts[row["article"]] += 1
    require(all(row["total"] == counts[k] for k, row in posts.items()), "Incomplete discussion ledger")
    return posts, items


def compare(before, after):
    old, a = before
    new, b = after
    shared = old.keys() & new.keys()
    changes = {
        "added": len(b.keys() - a.keys()),
        "absent": len(a.keys() - b.keys()),
        "changed": sum(a[k] != b[k] for k in a.keys() & b.keys()),
        "newThreads": len(new.keys() - old.keys()),
        "absentThreads": len(old.keys() - new.keys()),
        "openedOrClosed": sum(old[k]["state"] != new[k]["state"] for k in shared),
        "threadCounts": sum(old[k]["total"] != new[k]["total"] for k in shared),
    }
    return {k: v for k, v in changes.items() if v}


def audit(stamp, *, additions=()):
    date(stamp, STAMP)
    threads = []
    entries = []
    for row in rows(ARCHIVE / "refreshed" / f"{stamp}-discussions.jsonl.gz"):
        require(isinstance(row, dict), "Unknown capture format")
        (entries if "id" in row else threads).append(row)
    current = ledger(threads, entries, digests=True)
    old = ledger(
        chain(rows(ARCHIVE / "confirmed-discussions.jsonl.gz"), additions),
        rows(ARCHIVE / "confirmed-comments.jsonl.gz"),
    )
    return {"threads": len(threads), "comments": len(entries), "differences": compare(old, current)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", help="UTC capture name, YYYYMMDDTHHMMSSZ")
    args = parser.parse_args()
    try:
        result = audit(args.capture)
    except (TransferError, ValueError, OSError, KeyError, TypeError, EOFError, RuntimeError):
        print("Discussion snapshot could not be verified.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(bool(result["differences"]))


if __name__ == "__main__":
    sys.exit(main())
