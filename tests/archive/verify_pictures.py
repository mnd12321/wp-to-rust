"""Read original uploads, repairs and static paths or each optional image through the new loopback server. No file leaves the VM."""

import argparse
import hashlib
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import unquote

# The inner worker sees only the checked release, never the user's source tree.
if __file__ == "<stdin>":
    sys.path.insert(0, str(Path.cwd() / "tools/transfer"))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from ingest import TYPES, recognized

WORK = threading.local()
SQL = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout='100s';
SELECT epoch FROM reader_freshness;
SELECT count(*),count(*) FILTER(WHERE
 w.path=b.path||'.webp' AND w.mime='image/webp' AND b.mime IN ('image/jpeg','image/png')
 AND co.byte_count<bo.byte_count AND w.action='keep' AND b.action='keep')
FROM picture_sources p
JOIN wp_image_routes w ON w.path_hash=p.choice_hash
JOIN wp_image_routes b ON b.path_hash=p.original_hash
JOIN media_objects bo ON bo.object_key=b.object_key
JOIN media_objects co ON co.object_key=w.object_key;
SELECT w.path,o.sha256,o.byte_count
FROM (SELECT DISTINCT choice_hash FROM picture_sources) p
JOIN wp_image_routes w ON w.path_hash=p.choice_hash
JOIN media_objects o ON o.object_key=w.object_key
ORDER BY p.choice_hash;
COMMIT;
"""


def require(allowed, reason):
    if not allowed:
        raise RuntimeError(reason)


def sql(stmt):
    result = subprocess.run(
        ["site/ops/psql.sh", "-qAt"], input=stmt, text=True, capture_output=True, timeout=150
    )
    require(result.returncode == 0, "inventory unavailable")
    return result.stdout.strip().splitlines()


ORIGINALS = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout='100s';
SELECT epoch FROM reader_freshness;
SELECT (SELECT count(*) FROM wp_image_routes)+(SELECT count(*) FROM wp_recovered)
 + (SELECT count(*) FROM wp_static_responses), (SELECT count(*) FROM wp_offloaded);
SELECT path,sha256,byte_count,mime,kind FROM (
 SELECT w.path_hash,w.path,o.sha256,o.byte_count,w.mime,'registered' AS kind
 FROM wp_image_routes w JOIN media_objects o ON o.object_key=w.object_key
 UNION ALL
 SELECT f.path_hash,f.path,o.sha256,o.byte_count,w.mime,'recovered'
 FROM wp_recovered f JOIN wp_image_routes w ON w.path_hash=f.target_hash
 JOIN media_objects o ON o.object_key=w.object_key
 UNION ALL
 SELECT path_hash,path,sha256,octet_length(content),mime,'static' FROM wp_static_responses
) records ORDER BY path_hash;
COMMIT;
"""


def decode_receipt(line, originals):
    fields = line.split("|")
    require(len(fields) == (5 if originals else 3), "invalid receipt")
    path, sha, size = fields[:3]
    mime, kind = fields[3:] if originals else ("image/webp", "choice")
    require(
        len(path) <= 4096
        and path.isascii()
        and re.fullmatch(r"/wp-content/uploads/(?:[a-zA-Z0-9._~/-]|%[0-9a-fA-F]{2})+", path)
        and re.fullmatch(r"[a-f0-9]{64}", sha)
        and re.fullmatch(r"0|[1-9][0-9]{0,7}", size)
        and int(size) <= 67108864,
        "invalid receipt",
    )
    try:
        parts = [unquote(s, errors="strict") for s in path.split("/")[3:]]
    except UnicodeDecodeError:
        raise RuntimeError("invalid path") from None
    require(
        all(p not in {"", ".", ".."} and not re.search(r"[/\\\x00-\x1f\x7f]", p) for p in parts),
        "invalid path",
    )
    extension = parts[-1].rsplit(".", 1)[-1].lower()
    if originals:
        if kind == "static":
            require(
                (extension == "png" and mime == "image/png" and size == "0")
                or (extension == "svg" and mime == "image/svg+xml" and 0 < int(size) <= 8192),
                "invalid static receipt",
            )
        else:
            require(
                kind in {"registered", "recovered"} and int(size) > 0 and TYPES.get(extension) == mime,
                "unexpected original",
            )
    else:
        require(
            int(size) > 0
            and re.fullmatch(r"/wp-content/uploads/20\d\d/(?:0[1-9]|1[0-2])/[^/?#\s]+\.webp", path),
            "unexpected alternative",
        )
    return path, sha, int(size), mime, kind


def read(line, originals):
    path, sha, size, mime, kind = decode_receipt(line, originals)
    if not hasattr(WORK, "client"):
        WORK.client = HTTPConnection("127.0.0.1", 4280, timeout=12)
    c = WORK.client
    c.request("GET", path, headers={"Accept": mime, "Accept-Encoding": "identity"})
    response = c.getresponse()
    require(
        response.status == 200
        and response.getheader("content-type") == mime
        and response.getheader("content-length") == str(size)
        and response.getheader("etag") == '"' + sha + '"'
        and "noindex" in response.getheader("x-robots-tag", "")
        and "no-store" in response.getheader("cache-control", ""),
        "wrong status or response headers",
    )
    digest = hashlib.sha256()
    count = 0
    while part := response.read(65536):
        if not count and kind != "static":
            require(recognized(part, mime), "invalid signature")
        count += len(part)
        digest.update(part)
    require(count == size and digest.hexdigest() == sha, "changed body")
    return count


def inside(rate, sample, originals):
    require(
        os.uname().nodename.split(".")[0] == "econ-rust"
        and Path.cwd().parent == Path("/opt/econ-rust/releases")
        and Path("/opt/econ-rust/.dev-identity").read_text().strip() == "econ-rust-private-v1",
        "invalid destination",
    )
    epoch, stats, *rows = sql(ORIGINALS if originals else SQL)
    total, good = map(int, stats.split("|"))
    if originals:
        require(total == len(rows) > 0 and good == 0, "missing or offloaded original")
        print("Originals, static and repaired", total, flush=True)
    else:
        require(total == good and 0 < len(rows) <= total, "no eligible image or inconsistent pairing")
        print("Eligible links", total, "distinct URLs", len(rows), flush=True)
    if sample:
        rows = [
            r
            for i, r in enumerate(rows)
            if not i % max(1, len(rows) // 200) or r.endswith(("|recovered", "|static"))
        ]
    start = ticket = monotonic()
    received = 0
    with ThreadPoolExecutor(5) as pool:
        for i in range(0, len(rows), rate):
            jobs = []
            for row in rows[i : i + rate]:
                sleep(max(0, ticket - monotonic()))
                jobs.append(pool.submit(read, row, originals))
                ticket = max(ticket + 1 / rate, monotonic())
            for j, f in enumerate(jobs):
                try:
                    received += f.result()
                except Exception:
                    raise RuntimeError("Image response mismatch at offset " + str(i + j)) from None
            if (i + len(jobs)) // 5000 > i // 5000:
                print("Checked", i + len(jobs), "in", round(monotonic() - start), "s", flush=True)
    require(
        Path("/opt/econ-rust/current").resolve() == Path.cwd()
        and [epoch] == sql("BEGIN READ ONLY; SELECT epoch FROM reader_freshness; COMMIT;"),
        "inventory changed",
    )
    print(
        "Full GET, type, length and digest OK",
        len(rows),
        "URLs",
        received,
        "bytes",
        round(monotonic() - start),
        "s",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, choices=["vultr", "inside"])
    parser.add_argument("--rate", type=int, choices=range(3, 101), default=50)
    parser.add_argument("--sample", action="store_true")
    parser.add_argument(
        "--originals", action="store_true", help="Check the entire saved URL ledger including repairs"
    )
    args = parser.parse_args()
    if args.target == "inside":
        inside(args.rate, args.sample, args.originals)
        return
    f = Path(__file__).resolve()
    sys.path.insert(0, str(f.parents[2] / "tools/transfer"))
    from target import private_argv

    cmd = (
        "cd current\nexec python3 -IBu - --target inside --rate "
        + str(args.rate)
        + (" --sample" if args.sample else "")
        + (" --originals" if args.originals else "")
    )
    require(
        subprocess.run(private_argv(cmd), input=f.read_bytes(), cwd=f.parents[2]).returncode == 0,
        "readback failed",
    )


if __name__ == "__main__":
    main()
