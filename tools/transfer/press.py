"""Restartable private import. It never changes an existing revision or schedules publication."""

import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing

from catalog import encode_route
from ingest import apply, load_media, wire_name
from publication import (
    ARCHIVE,
    SAMPLE,
    combined_directory,
    combined_maps,
    media_rows,
    posts,
    require,
)
from target import Target, TransferError


def groups(rows, size):
    group = []
    for row in rows:
        group.append(row)
        if len(group) >= size:
            yield group
            group = []
    if group:
        yield group


def package(p, record, pilot):
    require(
        p["id"] == record["id"] and p["hash"] == record["digest"] and p["path"] == record["path"],
        "Post and map differ",
    )
    entry = {
        k: p[k]
        for k in (
            "id",
            "path",
            "guid",
            "published",
            "modified",
            "hash",
            "doc",
            "source",
            "hold",
            "searchReview",
        )
    }
    entry.update(images=record["images"], keys=record["keys"])
    if p["id"] in pilot:
        original = pilot[p["id"]]
        require(
            all(p[field] == original[field] for field in ("id", "path", "guid", "hash", "source")),
            "Pilot and original source no longer agree",
        )
        require(
            all(
                a["sourceKey"] == b["sourceKey"]
                for a, b in zip(p["doc"]["blocks"], original["doc"]["blocks"], strict=True)
            ),
            "Inconsistent pilot blocks",
        )
        entry["initial"] = original["doc"]
    return entry


def stream_payload(mapping, pilot):
    missing = set(mapping)
    for p in posts():
        missing.remove(p["id"])
        yield package(p, mapping[p["id"]], pilot)
    require(not missing, "Missing post from source")


def required_media(assets, mapping, pilot, directory):
    people = {d["byline"] for d in directory if d["kind"] == "author"}
    tags = {d["name"] for d in directory if d["kind"] == "tag"}
    required = set()
    seen = set()
    for p in stream_payload(mapping, pilot):
        doc = p["doc"]
        require(doc["author"] in people and set(doc["tags"]) <= tags, "Missing byline or tag address")
        if doc["featured"]:
            seen.add(doc["featured"])
        for b in doc["blocks"]:
            if b["kind"] == "image":
                seen.add(b["asset"])
                required.add(encode_route(wire_name(b["variant"]))[0].hex())
        required.update(p["keys"])
    require(seen == assets.keys(), "Missing or unused attachment")
    for m in assets.values():
        for name in ("path", "thumb"):
            required.add(encode_route(wire_name(m[name]))[0].hex())
    return required


def verify_objects(target, objects):
    for batch in groups(objects.items(), 5000):
        with target.stream() as out:
            for key, (digest, size) in batch:
                require(
                    re.fullmatch("[a-f0-9]{64}-(wp|full|thumb)", key)
                    and re.fullmatch("[a-f0-9]{64}", digest)
                    and type(size) is int
                    and 0 < size <= 67108864,
                    "Invalid local object receipt",
                )
                out.write(f"verify {key} {digest} {size}\n".encode())
            out.write(b"end\n")


def reconcile_media(target, required):
    file = ARCHIVE / "image-plan.sqlite"
    require(file.is_file() and not file.is_symlink(), "Missing protected path receipts")
    expected = {}
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for ident, digest, n in db.execute("SELECT id,sha,bytes FROM progress"):
            if ident.hex() in required:
                expected[ident.hex()] = (digest.hex(), n)
    require(expected.keys() == required, "Source transfer and validation have not completed")
    objects = {}
    sql = """SELECT r.path_hash,o.object_key,o.sha256,o.byte_count
       FROM wp_image_routes r JOIN media_objects o USING(object_key)
       LEFT JOIN wp_offloaded x USING(object_key) WHERE r.action='keep' AND x.object_key IS NULL"""
    for line in target.sql(sql).splitlines():
        ident, key, digest, n = line.split("|")
        if ident not in required:
            continue
        require(
            expected.pop(ident) == (digest, int(n)),
            "Registered path no longer matches the source checksum",
        )
        require(objects.setdefault(key, (digest, int(n))) == (digest, int(n)), "Object key collision")
    require(not expected, "Some article images are not yet on the private destination")
    verify_objects(target, objects)
    print("Physical content verified", len(objects), "objects for", len(required), "routes", flush=True)


def history(target):
    """Freeze immutable keys, not mutable head pointers. Concurrent new revisions are allowed."""
    raw = target.sql("""
     SELECT 'v',article_id,rev,encode(sha256(convert_to(row_to_json(v)::text,'UTF8')),'hex') FROM versions v
     UNION ALL
     SELECT 'e',id,rev,encode(sha256(convert_to(row_to_json(e)::text,'UTF8')),'hex') FROM events e
     UNION ALL
     SELECT 'r',0,0,encode(sha256(convert_to(row_to_json(r)::text,'UTF8')),'hex') FROM requests r;
    """)
    return set(raw.splitlines())


def protected(target, initial):
    require(initial <= history(target), "Existing revision, command receipt or event changed")
    require(
        target.sql(
            """SELECT count(*) FROM events e JOIN wp_imports w ON w.article_id=e.article_id WHERE rev=1"""
        )
        == "0",
        "Import must not create dispatch events",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["disposable", "vultr"], required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    target = Target(args.target)
    assets = media_rows()
    directory = combined_directory()
    mapping = {p["id"]: p for p in combined_maps()}
    pilot = {p["id"]: p for p in json.loads(SAMPLE.read_bytes())["articles"]}
    required = required_media(assets, mapping, pilot, directory)
    print(
        f"Validated {len(mapping)} source articles and {len(assets)} attachments. Need {len(required)} URLs.",
        flush=True,
    )
    initial = history(target)
    reconcile_media(target, required)
    if args.verify_only:
        return
    require(
        target.sql("SELECT count(*) FROM wp_reconciliation").isdigit(),
        "Destination schema not installed",
    )
    print("Directory changes", apply(target, "directory.sql", directory), flush=True)
    registered = 0
    for group in groups(assets.values(), 800):
        registered += load_media(target, group)
    print("New media", registered, flush=True)
    added = count = 0
    for group in groups(stream_payload(mapping, pilot), 200):
        added += apply(target, "articles.sql", group)
        count += len(group)
        if count % 1000 == 0:
            print(f"Verified {count}/{len(mapping)} articles", flush=True)
    protected(target, initial)
    require(
        target.sql("SELECT count(*) FROM wp_reconciliation") == str(count),
        "Article result not reconciled",
    )
    print(
        f"Added {added} posts. Reconciled {count - added} existing posts and preserved {len(initial)} prior history entries."
    )


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Unable to validate staging import. No further batches attempted.")
