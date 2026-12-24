"""Bind supplemental public files and approved comment threads to an immutable increment."""

import json
from collections import Counter
from contextlib import closing

from catalog import open_catalog
from discussion_diff import fingerprint, ledger
from ingest import Record, check_bytes
from publication import ARCHIVE, require
from snapshot_diff import STAMP, date, distinct, local, rows, valid_id
from target import checked_catalog


def read(path):
    return json.loads(local(path).read_bytes(), object_pairs_hook=distinct)


def optional(path):
    if path.is_symlink() or path.exists():
        return local(path)
    return None


def parse_uploads(entries, owners):
    """An unowned sidecar is addressable, but never assumed interchangeable."""
    require(isinstance(entries, list) and 0 < len(entries) <= 5000, "Invalid supplemental photo list")
    result = {}
    full = set()
    associated = set()
    originals = set()
    sidecars = set()
    for row in entries:
        require(
            row.keys() == {"name", "key", "wire", "sha", "size", "mime", "width", "height", "owners"}
            and isinstance(row["owners"], list),
            "Unexpected supplemental fields",
        )
        name = row["name"]
        record = Record.create(name, row["sha"], row["size"], row["mime"], row["owners"])
        require(
            record.fingerprint == row["key"]
            and record.path == row["wire"]
            and record.fingerprint not in result,
            "Changed or duplicate upload URL",
        )
        x, y = row["width"], row["height"]
        require(
            all(type(dim) is int and 0 < dim <= 20000 for dim in (x, y)) and x * y <= 100_000_000,
            "Invalid photo dimensions",
        )
        if not record.owners:
            require(name.endswith(".webp"), "Detached photo")
            sidecars.add(name[:-5])
        else:
            originals.add(name)
        for num, role, w, h in record.owners:
            require(
                valid_id(num)
                and num in owners
                and owners[num].rsplit("/", 1)[0] == name.rsplit("/", 1)[0],
                "Unrelated attachment",
            )
            require(
                (x, y) == (w, h) or role == "original" and w == h == 0,
                "Conflicting attachment dimensions",
            )
            if role == "full":
                require(owners[num] == name and num not in full, "Unverified main image")
                full.add(num)
            associated.add(num)
        result[record.fingerprint] = record
    require(
        full == associated and full and sidecars <= originals, "Missing main image or detached sidecar"
    )
    # A WebP sidecar has an independent path. Only equal pixel dimensions
    # can inherit the matching size's owner. Delivery requires a separate
    # decoded-image comparison and a smaller payload.
    source = {entry["name"]: entry for entry in entries}
    for base in sidecars:
        image, sibling = source[base], source[base + ".webp"]
        if (image["width"], image["height"]) == (sibling["width"], sibling["height"]):
            result[sibling["key"]].owners = [
                [n, "webp:" + role, w, h]
                for n, role, w, h in image["owners"]
                if role != "original" and len(role) <= 75
            ]
    return list(result.values())


def data(folder, record):
    src = local(folder / "upload-bytes" / record.digest)
    require(src.stat().st_size == record.size, "Changed upload length")
    result = src.read_bytes()
    check_bytes(record, result)
    return result


def uploads(folder):
    path = optional(folder / "upload-ledger.json")
    manifest = optional(folder / "new-uploads.json")
    if not path and not manifest:
        return []
    require(path and manifest, "Missing upload evidence")
    entries = read(path)
    assets = {a["id"]: a["file"] for a in rows(folder / "confirmed-attachments.jsonl.gz")}
    result = parse_uploads(entries, assets)
    require(
        {r["key"]: {k: r[k] for k in ("name", "wire", "owners")} for r in entries if r["owners"]}
        == read(manifest),
        "Upload list differs from attachment metadata",
    )
    with closing(open_catalog(checked_catalog()[0])) as db:
        for r in result:
            require(
                not db.execute(
                    "SELECT 1 FROM files WHERE id=?", (bytes.fromhex(r.fingerprint),)
                ).fetchone(),
                "Upload collides with a frozen pathname",
            )
            data(folder, r)
    return result


def additions(folder):
    path = optional(folder / "approved-additions.json")
    if not path:
        return []
    items = read(path)
    require(isinstance(items, list) and 0 < len(items) <= 500, "Unexpected discussion additions")
    return items


def reconcile(old, snapshot, current, new_threads, items):
    """Rebuild the entire approval ledger. Statistics alone never authorize a change."""
    original, prior = old
    threads = {k: dict(v) for k, v in original.items()}
    expected = dict(prior)
    items = list(items)
    growth = Counter()
    for row in items:
        digest = fingerprint(row)
        key = row["article"]
        require(
            key in original and row["id"] not in expected,
            "Approval must be new and refer to an original article",
        )
        expected[row["id"]] = (key, digest)
        growth[key] += 1
        threads[key]["total"] += 1
    # A feed can list the newest reply first. Resolve the complete inventory
    # before checking its owner, never reinterpret a missing parent as a root.
    for row in items:
        parent = row["parent"]
        if parent:
            require(
                parent < row["id"] and parent in expected and expected[parent][0] == row["article"],
                "Approved reply requires an earlier public parent on the same article",
            )
    for row in new_threads:
        key = row["article"]
        require(key not in threads and row["total"] == 0, "Changed or repeated new thread")
        threads[key] = row
    fresh, records = [], []
    for entry in snapshot:
        (records if "id" in entry else fresh).append(entry)
    require(
        ledger(fresh, records, digests=True) == (threads, expected)
        and threads.keys() == current.keys()
        and all(current[key]["comments"] == v["total"] for key, v in threads.items()),
        "Approved content, ownership, thread state or totals changed",
    )
    return dict(growth)


def verify_discussions(folder, current, stamp=None):
    if stamp is None:
        stamp = local(folder / "discussion-stamp.txt").read_text().strip()
    date(stamp, STAMP)
    require(stamp >= folder.name, "Stale approval snapshot")
    old = ledger(
        rows(ARCHIVE / "confirmed-discussions.jsonl.gz"), rows(ARCHIVE / "confirmed-comments.jsonl.gz")
    )
    snapshot = rows(ARCHIVE / "refreshed" / f"{stamp}-discussions.jsonl.gz")
    return reconcile(old, snapshot, current, read(folder / "changes.json"), additions(folder))
