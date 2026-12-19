"""Fail a rehearsal on changes to saved public post metadata. Never contacts WordPress."""

import argparse
import gzip
import json
import re
import sys
from collections import defaultdict
from datetime import datetime

from publication import ARCHIVE, delta_input, require
from target import TransferError

FIELDS = set("id slug guid title author published modified excerpt sha comments meta terms".split())
PRIMARY = "rank_math_primary_category"
META = {PRIMARY, "_thumbnail_id", "rank_math_description", "rank_math_title", "rank_math_focus_keyword"}
STAMP = "%Y%m%dT%H%M%SZ"


def local(path):
    require(path.resolve() == path and path.is_file(), "Missing or linked archive input")
    return path


def distinct(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "Repeated metadata key")
    return obj


def rows(path):
    with gzip.open(local(path)) as source:
        for line in source:
            yield json.loads(line, object_pairs_hook=distinct)


def date(value, fmt):
    try:
        require(datetime.strptime(value, fmt).strftime(fmt) == value, "Noncanonical timestamp")
    except (TypeError, ValueError):
        raise TransferError("Invalid snapshot timestamp") from None


def valid_id(key):
    return type(key) is int and 0 < key < 200_000_000


def canonical(entry):
    meta = entry["meta"]
    require(
        isinstance(meta, dict)
        and PRIMARY in meta
        and meta.keys() <= META
        and all(isinstance(v, str) for v in meta.values()),
        "Unexpected post metadata",
    )
    require(isinstance(entry["terms"], list), "Missing taxonomy")
    seen = set()
    category = None
    for t in entry["terms"]:
        require(
            isinstance(t, dict)
            and t.keys() == {"id", "kind", "slug", "name"}
            and valid_id(t["id"])
            and t["id"] not in seen
            and t["kind"] in ("category", "post_tag")
            and all(isinstance(t[k], str) and t[k] for k in ("name", "slug")),
            "Invalid taxonomy row",
        )
        seen.add(t["id"])
        if t["kind"] == "category" and str(t["id"]) == meta[PRIMARY]:
            category = t["slug"]
    require(category and re.fullmatch("[a-z]+", category), "Unknown primary section")
    slug = entry["slug"]
    require(
        slug not in (".", "..") and re.fullmatch(r"(?:[a-zA-Z0-9._~-]|%[a-fA-F0-9]{2})+", slug),
        "Invalid post slug",
    )
    return f"/{category}/{slug}/"


def index(entries):
    by_id = {}
    paths = set()
    for entry in entries:
        require(
            isinstance(entry, dict)
            and entry.keys() == FIELDS
            and valid_id(entry["id"])
            and entry["id"] not in by_id
            and type(entry["comments"]) is int
            and entry["comments"] >= 0
            and all(
                isinstance(entry[k], str) and (entry[k] or k == "excerpt")
                for k in FIELDS - {"id", "comments", "terms", "meta"}
            )
            and re.fullmatch(r"[a-f0-9]{64}", entry["sha"]),
            "Invalid or repeated public post",
        )
        for k in ("published", "modified"):
            date(entry[k], "%Y-%m-%dT%H:%M:%SZ")
        path = canonical(entry)
        require(path not in paths, "Duplicate public path")
        paths.add(path)
        by_id[entry["id"]] = dict(entry, path=path, terms=sorted(entry["terms"], key=lambda t: t["id"]))
    require(by_id, "Empty public post snapshot")
    return by_id


def compare(before, current, threads):
    # A separate approved comment import may be newer than the original post export.
    counts = {}
    for t in threads:
        require(
            isinstance(t, dict)
            and t.keys() == {"article", "total", "state"}
            and valid_id(t["article"])
            and t["article"] not in counts
            and t["state"] in ("open", "closed")
            and type(t["total"]) is int
            and t["total"] >= 0,
            "Invalid comment ledger",
        )
        counts[t["article"]] = t["total"]
    require(counts.keys() == before.keys(), "Article and comment ledgers disagree")
    changes = defaultdict(list)
    for key in sorted(before.keys() | current.keys()):
        if key not in before:
            changes["added"].append(key)
        elif key not in current:
            changes["absent"].append(key)
        else:
            for field, expected in dict(before[key], comments=counts[key]).items():
                if current[key][field] != expected:
                    changes[field].append(key)
    return dict(changes)


def summarize(changes):
    return {
        "affected": len(set().union(*changes.values())),
        "differences": {k: len(v) for k, v in changes.items()},
    }


def baseline():
    yield from rows(ARCHIVE / "metadata.jsonl.gz")
    local(ARCHIVE / "published-delta.json")
    for row in delta_input():  # Verify against the original body before approved removals.
        yield {k: v for k, v in row.items() if k != "body"}


def audit(stamp):
    date(stamp, STAMP)
    before = index(baseline())
    current = index(rows(ARCHIVE / "refreshed" / f"{stamp}.jsonl.gz"))
    stats = {
        "baseline": len(before),
        "current": len(current),
        "comments": sum(x["comments"] for x in current.values()),
    }
    return stats, compare(before, current, rows(ARCHIVE / "confirmed-discussions.jsonl.gz"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", help="UTC capture name, YYYYMMDDTHHMMSSZ")
    parser.add_argument(
        "--ids", action="store_true", help="Also list changed public IDs by field for local review"
    )
    args = parser.parse_args()
    try:
        counts, changes = audit(args.capture)
    except (TransferError, ValueError, OSError, KeyError, TypeError, EOFError, RuntimeError):
        print("Invalid or incomplete archive inputs. No comparison accepted.", file=sys.stderr)
        return 2
    report = dict(counts, **summarize(changes))
    if args.ids:
        report["ids"] = changes
    print(json.dumps(report, sort_keys=True))
    return int(bool(changes))


if __name__ == "__main__":
    sys.exit(main())
