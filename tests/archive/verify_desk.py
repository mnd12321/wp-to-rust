"""List latency and reply equivalence for the private, isolated archive rehearsal."""

import gzip
import json
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/transfer"))
from target import Target


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    Target("disposable")
    assert (
        subprocess.check_output(["site/ops/compose.sh", "port", "gateway", "4280"], cwd=ROOT).strip()
        == b"127.0.0.1:4281"
    )
    items = []
    with gzip.open(ROOT / ".local/dev/archive/posts.jsonl.gz") as stream:
        for line in stream:
            row = json.loads(line)
            doc = row["doc"]
            items.append(
                (row["modified"], row["id"], doc["title"], doc["category"], doc["author"], doc["tags"])
            )
    items.sort(reverse=True)
    grouped = {
        "all": ({}, items),
        "published": ({"status": "published"}, items),
        "middle": ({"status": "published", "page": 101}, items),
        "empty": ({"status": "scheduled"}, []),
        "title/author/tag": (
            {"q": "서울"},
            [r for r in items if "서울" in " ".join([r[2], r[4], *r[5]])],
        ),
        "byline": ({"author": items[0][4]}, [r for r in items if r[4] == items[0][4]]),
        "category": ({"category": "car", "page": 3}, [r for r in items if r[3] == "car"]),
    }
    with closing(HTTPConnection("127.0.0.1", 4281, timeout=20)) as client:
        for name, (params, expected) in grouped.items():
            times = []
            for _ in range(3):
                start = perf_counter()
                client.request("GET", "/api/articles?" + urlencode(params))
                res = client.getresponse()
                assert res.status == 200
                payload = json.loads(res.read())
                times.append(round((perf_counter() - start) * 1000))
                assert payload["total"] == len(expected)
                pos = (params.get("page", 1) - 1) * 24
                assert [(v["id"], v["title"], v["category"], v["author"]) for v in payload["items"]] == [
                    row[1:5] for row in expected[pos : pos + 24]
                ]
                assert all(
                    datetime.fromisoformat(v["modified"]) == datetime.fromisoformat(r[0])
                    for v, r in zip(payload["items"], expected[pos : pos + 24], strict=True)
                )
                assert payload["counts"] == {"published": len(items)}
                assert len(payload["authors"]) == 11
            print(
                f"Desk {name} median {median(times)}ms. Result count, order, dates and filters OK",
                flush=True,
            )


if __name__ == "__main__":
    main()
