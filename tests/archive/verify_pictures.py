"""Read original uploads, repairs and static paths or each optional image through the new loopback server. No file leaves the VM."""

import argparse
import fcntl
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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


def fingerprint(release, epoch, stats, code, originals, rows):
    # Cover the entire ordered set, including paths we have yet to visit.
    stamp = hashlib.sha256()
    for value in (release, epoch, stats, code, "original" if originals else "webp"):
        stamp.update(value.encode("ascii") + b"\0")
    for line in rows:
        stamp.update(line.encode("utf-8") + b"\0")
    return stamp.hexdigest()


def ticket(marker, count):
    value = hashlib.sha256(f"{marker}:{count}".encode()).hexdigest()
    return f"{count}:{value}"


def parse_ticket(token):
    require(re.fullmatch(r"[1-9][0-9]{0,8}:[0-9a-f]{64}", token), "Invalid progress marker")
    return int(token.split(":", 1)[0])


def restart(token, marker, rows, originals):
    if token is not None:
        n = parse_ticket(token)
        if n < len(rows) and token == ticket(marker, n):
            return n, sum(decode_receipt(rows[i], originals)[2] for i in range(n))
    return 0, 0


@contextmanager
def cursor_file(folder, originals):
    # One writer. The local marker contains a count and a digest, no filenames.
    require(folder.resolve() == folder, "Unsafe proof directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / ("original.progress" if originals else "webp.progress")
    fd = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        require(
            info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0, "Private proof folder required"
        )
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        token = None
        if path.is_symlink() or path.exists():
            meta = path.lstat()
            require(
                stat.S_ISREG(meta.st_mode)
                and meta.st_nlink == 1
                and meta.st_size <= 80
                and meta.st_uid == os.geteuid()
                and meta.st_mode & 0o077 == 0,
                "Unsafe progress file",
            )
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "r", encoding="ascii") as f:
                token = f.read(81)
            parse_ticket(token)

        def record(value):
            parse_ticket(value)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                try:
                    tmp.write(value.encode("ascii"))
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)

        yield token, record
        path.unlink(missing_ok=True)
    finally:
        os.close(fd)


def continued_readback(argv, script, folder, originals):
    with cursor_file(folder, originals) as (prior, record):
        digest = hashlib.sha256(script).hexdigest()
        flags = " --proof-code " + digest
        if prior is not None:
            flags += " --prior " + prior
        done = False
        with subprocess.Popen(argv(flags), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                process.stdin.write(script)
                process.stdin.close()
                for raw in process.stdout:
                    line = raw.decode("utf-8").rstrip("\n")
                    if line.startswith("Progress "):
                        record(line.removeprefix("Progress "))
                    else:
                        print(line, flush=True)
                        done = line.startswith("Full GET, type, length and digest OK ")
            except BaseException:
                process.terminate()
                raise
            require(
                process.wait() == 0 and done,
                "Interrupted proof. Use the same --resume command to continue.",
            )


def running_build():
    folder = Path.cwd()
    require(Path("/opt/econ-rust/current").resolve() == folder, "Private release changed")
    release = subprocess.run(
        ["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--build-id"],
        capture_output=True,
        timeout=20,
        check=True,
        text=True,
    ).stdout.strip()
    require(
        re.fullmatch(r"[0-9a-f]{64}", release) and folder.name.startswith(release[:12] + "."),
        "Unexpected running build",
    )
    return folder.name + "/" + release


def inside(rate, sample, originals, code=None, prior=None):
    require(
        os.uname().nodename.split(".")[0] == "econ-rust"
        and Path.cwd().parent == Path("/opt/econ-rust/releases")
        and Path("/opt/econ-rust/.dev-identity").read_text().strip() == "econ-rust-private-v1",
        "invalid destination",
    )
    build = running_build()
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
    offset = received = 0
    marker = None
    if code:
        marker = fingerprint(build, epoch, stats, code, originals, rows)
        offset, received = restart(prior, marker, rows, originals)
        print("Verified prior partial requests", offset, flush=True)
    start = due = monotonic()
    with ThreadPoolExecutor(5) as pool:
        for i in range(offset, len(rows), rate):
            jobs = []
            for row in rows[i : i + rate]:
                sleep(max(0, due - monotonic()))
                jobs.append(pool.submit(read, row, originals))
                due = max(due + 1 / rate, monotonic())
            for j, f in enumerate(jobs):
                try:
                    received += f.result()
                except Exception:
                    raise RuntimeError("Image response mismatch at offset " + str(i + j)) from None
            if (i + len(jobs)) // 5000 > i // 5000:
                finished = i + len(jobs)
                print("Checked", finished, "in", round(monotonic() - start), "s", flush=True)
                if marker and finished < len(rows):
                    print("Progress", ticket(marker, finished), flush=True)
    require(
        running_build() == build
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
    parser.add_argument(
        "--resume", action="store_true", help="Keep local progress only until a full run succeeds"
    )
    parser.add_argument("--proof-code", help=argparse.SUPPRESS)
    parser.add_argument("--prior", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.sample and (args.resume or args.proof_code or args.prior):
        parser.error("Samples do not reuse or save progress")
    if args.target == "inside":
        if (
            args.resume
            or (args.prior and not args.proof_code)
            or (args.proof_code and not re.fullmatch(r"[0-9a-f]{64}", args.proof_code))
        ):
            parser.error("Bad progress options")
        inside(args.rate, args.sample, args.originals, args.proof_code, args.prior)
        return
    if args.proof_code or args.prior:
        parser.error("Use --resume")
    f = Path(__file__).resolve()
    sys.path.insert(0, str(f.parents[2] / "tools/transfer"))
    from target import private_argv

    cmd = (
        "cd current\nexec python3 -IBu - --target inside --rate "
        + str(args.rate)
        + (" --sample" if args.sample else "")
        + (" --originals" if args.originals else "")
    )
    if args.resume:
        folder = f.parents[2] / ".local/dev/image-proof"
        continued_readback(
            lambda flags: private_argv(cmd + flags), f.read_bytes(), folder, args.originals
        )
        return
    require(
        subprocess.run(private_argv(cmd), input=f.read_bytes(), cwd=f.parents[2]).returncode == 0,
        "readback failed",
    )


if __name__ == "__main__":
    main()
