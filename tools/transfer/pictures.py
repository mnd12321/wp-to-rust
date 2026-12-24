"""Offer only smaller, decoded, visually consistent alternatives on the private server."""

import argparse
import re
import subprocess
from itertools import islice
from pathlib import Path
from time import monotonic

from target import BASE, Target, TransferError

KEY = re.compile(r"[0-9a-f]{64}-(?:wp|full|thumb)")
SHA = re.compile(r"[0-9a-f]{64}")
ROW = re.compile(r"image/(?:jpeg|png) [1-9][0-9]{0,4} [1-9][0-9]{0,4}")


def receipt(objects, key):
    if key not in objects or not KEY.fullmatch(key):
        raise TransferError("No matching object")
    digest, size = objects[key]
    if not (SHA.fullmatch(digest) and type(size) is int and 0 < size <= 67108864):
        raise TransferError("Invalid object receipt")
    return key, digest, str(size)


def predicates(scope):
    """The default compares all paths. A missing or empty subset must never widen it."""
    if scope is None:
        return "TRUE", "TRUE"
    if (
        not isinstance(scope, (set, frozenset))
        or not 1 <= len(scope) <= 5000
        or not all(type(k) is str and SHA.fullmatch(k) for k in scope)
    ):
        raise TransferError("Invalid supplemental path selection")
    keys = ",".join("'" + k + "'" for k in sorted(scope))
    return (f"b.path_hash IN ({keys}) AND w.path_hash IN ({keys})", f"original_hash IN ({keys})")


def candidates(target, *, scope=None):
    query = """SELECT DISTINCT b.object_key,w.object_key
        FROM wp_image_routes b
        JOIN wp_image_routes w ON w.path=b.path||'.webp'
        JOIN media_objects bo ON bo.object_key=b.object_key
        JOIN media_objects wo ON wo.object_key=w.object_key
        WHERE b.mime IN ('image/jpeg','image/png') AND w.mime='image/webp'
        AND b.action='keep' AND w.action='keep' AND wo.byte_count<bo.byte_count
        AND (__INCLUDED__)
        ORDER BY 1,2""".replace("__INCLUDED__", predicates(scope)[0])
    return [tuple(row.split("|")) for row in target.sql(query).splitlines()]


def inspect(target, objects, pairs):
    """Only a pass/fail result and dimensions return. Samples stay in the offline process."""
    if not pairs:
        raise TransferError("Missing candidates")
    lines = []
    for a, b in pairs:
        line = " ".join(("pair", *receipt(objects, a), *receipt(objects, b)))
        lines.append(line + "\n")
    proc = subprocess.run(
        target.command(["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--stage-media"]),
        cwd=BASE,
        input=("".join(lines) + "end\n").encode("ascii"),
        capture_output=True,
        timeout=420,
    )
    records = proc.stdout.decode("ascii").splitlines()
    if proc.returncode or len(records) != len(lines) + 1 or records.pop() != "objects verified":
        raise TransferError("Incomplete readback or changed object")
    found = {}
    for pair, line in zip(pairs, records, strict=True):
        if line == "- 0 0":
            continue
        if not ROW.fullmatch(line):
            raise TransferError("Unexpected shape")
        mime, w, h = line.split()
        found[pair] = (mime, int(w), int(h))
    return found


def register(target, objects, shapes, *, scope=None):
    if not shapes and scope is None:
        raise TransferError("Missing evidence")
    rows = []
    for (a, b), (mime, w, h) in shapes.items():
        if (
            type(w) is not int
            or type(h) is not int
            or max(w, h) > 12000
            or not ROW.fullmatch(f"{mime} {w} {h}")
        ):
            raise TransferError("Invalid dimensions or format")
        rows.append("\t".join((*receipt(objects, a), *receipt(objects, b), mime, str(w), str(h))))
    sql = Path(__file__).with_suffix(".sql").read_text()
    paths, registered = predicates(scope)
    for key, val in (
        ("__INCLUDED__", paths),
        ("__REGISTERED__", registered),
        ("__SHAPES__\n", "".join(row + "\n" for row in rows)),
    ):
        if sql.count(key) != 1:
            raise TransferError("Unexpected registration template")
        sql = sql.replace(key, val)
    reply = target.sql(sql)
    if not re.fullmatch(r"\d+\|\d+", reply):
        raise TransferError("Missing registration evidence")
    total, added = map(int, reply.split("|"))
    return total, added


def main():
    from storage_audit import audit

    cli = argparse.ArgumentParser()
    cli.add_argument("--target", choices=["vultr"], required=True)
    cli.add_argument("--apply", action="store_true")
    cli.add_argument("--increment")
    cli.add_argument("--supplement-only", action="store_true")
    args = cli.parse_args()
    if args.supplement_only and not args.increment:
        cli.error("--supplement-only requires --increment")
    target = Target(args.target)
    shapes = {}
    objects = {}
    scope = None

    def readback(host, archive):
        objects.update(archive)
        pairs = candidates(host, scope=scope)
        iterator = iter(pairs)
        checked = set()
        start = monotonic()
        done = 0
        while batch := list(islice(iterator, 1200)):
            shapes.update(inspect(host, archive, batch))
            checked.update(k for pair in batch for k in pair)
            done += len(batch)
            print(
                "Compared",
                done,
                "of",
                len(pairs),
                "pairs,",
                len(shapes),
                "eligible, elapsed",
                round(monotonic() - start),
                "s",
                flush=True,
            )
        return checked

    if args.supplement_only:
        from increment_evidence import uploads
        from press import verify_objects
        from publication import ARCHIVE
        from snapshot_diff import STAMP, date
        from storage_audit import verify_supplement

        date(args.increment, STAMP)
        records = uploads(ARCHIVE / "increments" / args.increment)
        scope = {r.fingerprint for r in records}
        predicates(scope)
        if len(scope) != len(records):
            raise TransferError("Repeated supplemental path")
        archive = verify_supplement(target.sql, records)
        checked = readback(target, archive)
        if unchecked := archive.keys() - checked:
            verify_objects(target, {k: archive[k] for k in unchecked})
        print("Supplement only, paths", len(scope), flush=True)
    else:
        audit(target, True, readback, capture=args.increment)
    print("Verified", len(objects), "files with", len(shapes), "matching pairs", flush=True)
    if args.apply:
        for _ in range(2):
            total, added = register(target, objects, shapes, scope=scope)
            print("Approved smaller siblings", total, "newly registered", added, flush=True)
            if not added:
                return
        raise TransferError("Second pass was not idempotent")


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        raise SystemExit(str(exc))
