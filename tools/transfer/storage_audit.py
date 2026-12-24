"""Private readback of public URL spelling, content, placement and attachment relationships.

No incoming transfer, registration, deletion or archive writes. The --verify-bytes
step also reads every registered image object through the private server binary.
"""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from itertools import islice
from time import monotonic

from artifacts import inventory
from catalog import encode_route
from ingest import TYPES
from press import verify_objects
from publication import ARCHIVE, require
from target import Target, TransferError, checked_catalog

LOCAL_ROUTES = """
SELECT r.path_hash,encode(sha256(convert_to(r.path,'UTF8')),'hex'),
       r.mime,r.action,o.object_key,o.sha256,o.byte_count,
       coalesce((SELECT string_agg(concat_ws(',',media_id,kind,width,height),';')
                  FROM wp_image_owners a WHERE a.path_hash=r.path_hash),'')
 FROM wp_image_routes r JOIN media_objects o USING(object_key)
 LEFT JOIN wp_offloaded f USING(object_key)
 WHERE f.object_key IS NULL AND """
SQL = LOCAL_ROUTES + "r.path_hash BETWEEN '{lo}' AND '{hi}';"

SOURCE = """
SELECT p.id,p.filename,p.wire,p.rank,f.bytes,f.ext,f.digest,f.owners,
       CASE WHEN f.proposal='hold' THEN 'hold' ELSE coalesce(o.policy,f.proposal) END,
       g.sha,g.bytes,g.committed
 FROM paths p JOIN src.files f USING(id)
 LEFT JOIN src.objects o USING(digest) LEFT JOIN progress g USING(id)
 WHERE p.id BETWEEN ? AND ? AND f.ext<>'svg' AND f.bytes>0
"""


def names(pieces):
    return {tuple(map(str, group)) for group in pieces}


def expected(row):
    key, name, path, rank, n, ext, known, owners, policy, digest, count, status = row
    require(
        status == 1
        and count == n
        and isinstance(digest, bytes)
        and len(digest) == 32
        and n > 0
        and (known is None or known == digest)
        and ext in TYPES
        and name.rsplit(".", 1)[-1].lower() == ext
        and policy in ("hold", "keep", "review", "original")
        and encode_route(name) == (key, path),
        "Incomplete or conflicting path receipt",
    )
    return key.hex(), (
        hashlib.sha256(path.encode()).hexdigest(),
        TYPES[ext],
        policy,
        digest.hex(),
        n,
        names(json.loads(owners)),
        rank,
    )


def compare(index, parts, objects):
    key, path, mime, action, obj, sha, size, owners = parts
    require(key in index, "Unexpected or duplicate route")
    wanted = index.pop(key)
    observed = (path, mime, action, sha, int(size), names(e.split(",") for e in owners.split(";") if e))
    require(wanted[:6] == observed, "URL, MIME, action, content or attachment drift")
    require(
        objects.setdefault(obj, (sha, int(size))) == (sha, int(size)), "Conflicting object identifier"
    )
    return action, int(size)


def backup_rows(rows, sql):
    """Check individual candidate URLs against a restored DB, including shared local files."""
    records = {}
    for row in rows:
        key, info = expected(row)
        require(
            len(key) == 64 and key not in records and info[2] != "hold", "Unexpected archive candidate"
        )
        records[key] = info
    require(records, "Empty archive selection")
    objects = {}
    # Only path hashes from validated filename receipts go to the offline DB.
    while records:
        batch = {k: records[k] for k in islice(records, 800)}
        for k in batch:
            del records[k]
        query = LOCAL_ROUTES + "r.path_hash IN (" + ",".join("'" + k + "'" for k in batch) + ");"
        for line in sql(query).splitlines():
            compare(batch, line.split("|"), objects)
        require(not batch, "Restored catalog lacks original or review URL")
    require(len(objects) == len(set(sha for sha, _ in objects.values())), "Duplicate media in archive")
    return objects


def fresh_objects(rows, objects):
    # Preserve the original pack boundaries. A shared hash still belongs to
    # the base archive and never forces a second copy of a complete pack.
    seen = {digest for digest, _ in objects.values()}
    for (sha,) in rows:
        require(isinstance(sha, bytes) and len(sha) == 32, "Unconfirmed base image in archive")
        seen.discard(sha.hex())
    return {key: v for key, v in objects.items() if v[0] in seen}


def candidate_files(sql, *, capture=None):
    """Never authorize an offload. A copy of this subset is not a full media backup."""
    index = ARCHIVE / "image-plan.sqlite"
    require(index.is_file() and index.resolve() == index, "Missing protected index")
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=45)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS src", (checked_catalog()[0].as_uri() + "?mode=ro&immutable=1",))
        db.execute("PRAGMA query_only=ON")
        include = "proposal IN ('original','review')"
        n = db.execute("SELECT count(*) FROM src.files WHERE " + include).fetchone()[0]
        rows = list(db.execute(SOURCE + " AND f." + include, (b"\x00" * 32, b"\xff" * 32)))
        require(n > 0 and len(rows) == n, "Unaccounted archive candidate")
        objects = backup_rows(rows, sql)
        if capture:
            from increment_evidence import uploads
            from snapshot_diff import STAMP, date

            date(capture, STAMP)
            records = uploads(ARCHIVE / "increments" / capture)
            extra = verify_supplement(sql, records)
            additions = fresh_objects(db.execute("SELECT sha FROM progress WHERE committed=1"), extra)
            require(objects.keys().isdisjoint(additions), "Earlier object cannot be replaced")
            objects.update(additions)
            print("Additional paths", len(records), "new backup objects", len(additions), flush=True)
        print(
            "Recovery subset",
            n,
            "paths",
            len(objects),
            "files",
            sum(size for _, size in objects.values()),
            "bytes",
            flush=True,
        )
        return objects


def static(target):
    extras = {r["fingerprint"]: r for r in inventory()}
    total = 0
    raw = target.sql("""
 SELECT path_hash,encode(sha256(convert_to(path,'UTF8')),'hex'),mime,
   encode(sha256(content),'hex'),octet_length(content),owners FROM wp_static_responses""")
    for line in raw.splitlines():
        key, path, mime, sha, n, owners = line.split("|")
        require(key in extras, "Unexpected static resource")
        original = extras.pop(key)
        require(
            (path, mime, sha, json.loads(owners))
            == (
                hashlib.sha256(original["path"].encode()).hexdigest(),
                original["mime"],
                original["sha"],
                original["owners"],
            )
            and int(n) * 2 == len(original["data"]),
            "Changed static resource",
        )
        total += int(n)
    require(not extras, "Missing static resource")
    return total


def supplemental(records):
    return {
        r.fingerprint: (
            hashlib.sha256(r.path.encode()).hexdigest(),
            r.mime,
            r.action,
            r.digest,
            r.size,
            names(r.owners),
            0,
        )
        for r in records
    }


def verify_supplement(sql, records):
    wanted = supplemental(records)
    if not wanted:
        return {}
    require(
        len(wanted) == len(records)
        and all(len(key) == 64 and set(key) <= set("0123456789abcdef") for key in wanted),
        "Unexpected supplemental route keys",
    )
    keys = ",".join("'" + key + "'" for key in wanted)
    actual = sql(LOCAL_ROUTES + "r.path_hash IN (" + keys + ");")
    objects = {}
    for row in actual.splitlines():
        compare(wanted, row.split("|"), objects)
    require(
        not wanted and len(objects) == len({r.digest for r in records}),
        "Incomplete supplemental registry",
    )
    return objects


def verify(target, db, physical, readback=None, *, extras=()):
    begin = monotonic()
    status = target.sql("SELECT count(*),(SELECT count(*) FROM wp_offloaded) FROM wp_image_routes")
    wanted = db.execute("SELECT count(*) FROM src.files WHERE bytes>0 AND ext<>'svg'").fetchone()[0]
    extra = supplemental(extras)
    require(len(extra) == len(extras), "Repeated supplemental route")
    require(status == f"{wanted + len(extra)}|0", "Destination is not the complete all-local catalog")
    require(
        db.execute("SELECT count(*) FROM progress").fetchone()[0] == wanted, "Source receipts incomplete"
    )
    counters = Counter()
    objects = {}
    logical = 0
    for digit in "0123456789abcdef":
        lo, hi = digit + "0" * 63, digit + "f" * 63
        group = dict(expected(row) for row in db.execute(SOURCE, (bytes.fromhex(lo), bytes.fromhex(hi))))
        additional = {k: v for k, v in extra.items() if k.startswith(digit)}
        require(group.keys().isdisjoint(additional), "New upload collides with an older route")
        group.update(additional)
        received = target.sql(SQL.format(lo=lo, hi=hi))
        for record in received.splitlines():
            action, n = compare(group, record.split("|"), objects)
            counters[action] += 1
            logical += n
        require(not group, "Missing destination path")
        print("Compared", sum(counters.values()), "routes", round(monotonic() - begin), "s", flush=True)
    require(sum(counters.values()) == wanted + len(extra), "Route count drift")
    require(
        len({sha for sha, n in objects.values()}) == len(objects),
        "Multiple objects for the same image content",
    )
    original = static(target)
    total = logical + original
    allocated = sum(n for _, n in objects.values()) + original
    catalog = db.execute("SELECT count(*),sum(bytes) FROM src.files").fetchone()
    require(catalog == (wanted + 4, total - sum(r.size for r in extras)), "Catalog totals disagree")
    wanted += len(extra)
    print("Static exceptions 4, normal routes", dict(counters), flush=True)
    print(
        "All URLs",
        wanted + 4,
        "objects including static records",
        len(objects) + 4,
        "reused",
        wanted - len(objects),
        "logical bytes",
        total,
        "stored bytes",
        allocated,
        "saved bytes",
        total - allocated,
        flush=True,
    )
    if physical:
        checked = readback(target, objects) if readback else set()
        require(checked <= objects.keys(), "Unexpected comparison receipt")
        iterator = ((k, v) for k, v in objects.items() if k not in checked)

        offset = len(checked)
        while chunk := dict(islice(iterator, 20000)):
            verify_objects(target, chunk)
            offset += len(chunk)
            print(
                "Physical readback",
                offset,
                "of",
                len(objects),
                "objects",
                round(monotonic() - begin),
                "s",
                flush=True,
            )
    require(
        status == target.sql("SELECT count(*),(SELECT count(*) FROM wp_offloaded) FROM wp_image_routes"),
        "Destination changed during audit",
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--target", choices=["vultr"], required=True)
    cli.add_argument("--verify-bytes", action="store_true")
    cli.add_argument("--increment")
    args = cli.parse_args()
    audit(Target(args.target), args.verify_bytes, capture=args.increment)


def audit(target, physical, readback=None, *, capture=None):
    from increment_evidence import uploads
    from snapshot_diff import STAMP, date

    extras = []
    if capture:
        date(capture, STAMP)
        extras = uploads(ARCHIVE / "increments" / capture)
    index = ARCHIVE / "image-plan.sqlite"
    require(index.is_file() and index.resolve() == index, "Missing protected index")
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=45)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS src", (checked_catalog()[0].as_uri() + "?mode=ro&immutable=1",))
        verify(target, db, physical, readback, extras=extras)


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        raise SystemExit(str(exc))
