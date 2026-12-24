"""Feed eight existing article paths to the loopback-only browser lab via an anonymous pipe."""

import csv
import json
import os
import stat
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools/transfer"), str(ROOT / "tests/archive")]
from landing_urls import LOCAL, as_path
from publication import posts


def choose(items, search, discover):
    available = set(items)
    result = {"search": [], "discover": [], "stress": []}
    for label, rows in (("search", search), ("discover", discover)):
        scores = Counter()
        for path, clicks in rows:
            if type(clicks) is not int or clicks < 0:
                raise ValueError("Invalid click count")
            if path in available and clicks:
                scores[path] += clicks
        group = sorted(scores, key=lambda key: (-scores[key], key))[:2]
        if len(group) != 2:
            raise ValueError("Insufficient distinct stored landings")
        available.difference_update(group)
        result[label] = group
    if len(available) < 4:
        raise ValueError("Insufficient distinct article cases")
    for n in range(4):
        path = min(available, key=lambda key: (-items[key][n], key))
        available.remove(path)
        result["stress"].append(path)
    return result


def frozen():
    items = {}
    paths = {}
    for row in posts():
        key = row["path"]
        decoded = unquote(key, errors="strict")
        if decoded in paths:
            raise ValueError("Ambiguous article")
        paths[decoded] = key
        doc = row["doc"]
        items[key] = (
            len(doc["title"]),
            sum(b["kind"] == "image" for b in doc["blocks"]),
            sum(len(b.get("html", "")) for b in doc["blocks"]),
            -datetime.fromisoformat(row["published"]).timestamp(),
        )

    def landing(channel):
        p = LOCAL / "gsc" / f"{channel}-pages.csv"
        if p.is_symlink() or not p.is_file():
            raise ValueError("Expected local Search Console file")
        with p.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                path, _ = as_path(row[0])
                yield paths.get(unquote(path, errors="strict")), int(row[1])

    return choose(items, landing("Search"), landing("Discover"))


if __name__ == "__main__":
    if len(sys.argv) != 1 or not stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode):
        sys.exit("Pipe directly to the local browser lab")
    try:
        print(json.dumps(frozen(), separators=(",", ":")))
    except Exception:
        sys.exit("Sample unavailable. Check the private archive and Search Console inputs.")
