"""Every WordPress post-ID redirect on loopback. Do not request the production URLs."""

import argparse
import gzip
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/transfer"))
from target import Target


def redirects(group):
    count = 0
    with closing(HTTPConnection("127.0.0.1", 4281, timeout=10)) as client:
        for ident, path in group:
            tests = [(f"/?p={ident}", path), (f"/index.php?p={ident}&amp=1", path + "?amp=1")]
            if "%" in path:
                tests.extend(
                    [
                        (re.sub("%[a-f0-9]{2}", lambda m: m[0].upper(), path), "200"),
                        (path + "amp/", path + "?amp=1"),
                    ]
                )
            for url, location in tests:
                assert url.startswith("/") and not url.startswith("//")
                client.request("GET", url)
                response = client.getresponse()
                body = response.read()
                assert "noindex" in response.getheader("X-Robots-Tag", "")
                if location == "200":
                    assert response.status == 200
                    assert ('rel="canonical" href="https://econmingle.com' + path + '"').encode() in body
                else:
                    assert response.status == 301 and response.getheader("Location") == location, ident
                count += 1
    return count


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("--combined", action="store_true")
    args = cli.parse_args()
    Target("disposable")
    assert (
        subprocess.check_output(["site/ops/compose.sh", "port", "gateway", "4280"], cwd=ROOT).strip()
        == b"127.0.0.1:4281"
    )
    with gzip.open(ROOT / ".local/dev/archive/posts.jsonl.gz") as fp:
        rows = [(p["id"], p["path"]) for p in map(json.loads, fp)]
    assert len(rows) == 10388
    if args.combined:
        with gzip.open(ROOT / ".local/dev/archive/delta/posts.jsonl.gz") as fp:
            rows.extend((p["id"], p["path"]) for p in map(json.loads, fp))
        assert len(rows) == len(set(rows)) > 10388
    start = monotonic()
    with ThreadPoolExecutor(4) as pool:
        total = sum(pool.map(redirects, [rows[i::4] for i in range(4)]))
    print(f"{total} ID, AMP and percent-encoding requests matched in {monotonic() - start:.1f}s OK")


if __name__ == "__main__":
    main()
