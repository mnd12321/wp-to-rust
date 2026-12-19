"""Rehearse or import an offline, sealed image snapshot. Never contacts a source host."""

import argparse
from contextlib import closing
from dataclasses import asdict
import hashlib
from itertools import islice
import json
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from approval import Approval, read_exact
from catalog import CatalogError, encode_route, lookup, open_catalog
from ingest import HEX, MAX, TYPES, Record, check_bytes, wire_name, stage, commit
from target import DIR, Target, TransferError, checked_catalog


def checked_record(c, item):
    if (
        not isinstance(item, dict)
        or set(item) != {"path", "sha256", "size"}
        or type(item["size"]) != int
        or not 0 <= item["size"] <= MAX
        or not isinstance(item["sha256"], str)
        or not HEX.fullmatch(item["sha256"])
        or not isinstance(item["path"], str)
    ):
        raise TransferError("Unrecognized snapshot entry")
    relative = wire_name(item["path"])
    row = lookup(c, encode_route(relative)[0])
    if (
        row["bytes"] != item["size"]
        or row["ext"] != relative.rsplit(".", 1)[-1].lower()
        or (row["digest"] is not None and row["digest"].hex() != item["sha256"])
    ):
        raise TransferError("Snapshot no longer matches the reviewed catalog")
    if row["ext"] == "svg" or row["bytes"] == 0:
        return None
    policy = "hold" if row["proposal"] == "hold" else row["object_policy"]
    return Record.create(
        relative,
        item["sha256"],
        row["bytes"],
        TYPES[row["ext"]],
        json.loads(row["owners"]),
        action=policy,
        wire=item["path"],
    )


def pilot_records(c, media):
    selected = {}
    for m in media:
        r = checked_record(c, dict(path=m["path"], size=m["bytes"], sha256=m["digest"]))
        if (
            not r
            or m["mime"] != r.mime
            or r.fingerprint in selected
            or not any(i == m["id"] for i, *_ in r.owners)
        ):
            raise TransferError("Private sample does not match audited attachments")
        selected[r.fingerprint] = r
    for m in media:
        raw = wire_name(m["path"])
        stem, ext = raw.rsplit(".", 1)
        if not stem.endswith("-scaled") or m.get("variant"):
            continue
        extra = stem.removesuffix("-scaled") + f"-{m['width']}x{m['height']}." + ext
        fingerprint, url = encode_route(extra)
        try:
            row = lookup(c, fingerprint)
        except CatalogError:
            continue
        if (
            row["digest"] is None
            or row["digest"].hex() != m["digest"]
            or row["bytes"] != m["bytes"]
            or not any(
                i == m["id"] and kind not in ("full", "original") and (w, h) == (m["width"], m["height"])
                for i, kind, w, h in json.loads(row["owners"])
            )
        ):
            continue
        # An existing digest AND ownership record are required. Never create a guessed variant.
        extra_record = checked_record(c, dict(path=url, size=m["bytes"], sha256=m["digest"]))
        if extra_record:
            selected.setdefault(extra_record.fingerprint, extra_record)
    return list(selected.values())


def pilot(c, destination):
    sample = DIR.parent / "sample"
    media = json.loads((sample / "normalized.json").read_bytes())["media"]
    records = pilot_records(c, media)

    def body(r):
        return read_exact(sample / "payload", r.digest + "-full", r.size)

    for r in records:
        check_bytes(r, body(r))
    objects = {r.digest: r.size for r in records}
    extra = sum(r.size for r in records) - sum(objects.values())
    if (len(media), len(records), len(objects), extra) != (42, 44, 42, 1707076):
        raise TransferError("Pilot scope changed")
    report = dict(paths=len(records), objects=len(objects), savedBytes=extra)
    if destination:
        # On the private host an established immutable file must exist for every sample.
        if destination.name == "vultr":
            from ingest import existing

            if len(existing(destination, {r.digest: r for r in records})) != len(objects):
                raise TransferError("Private pilot only links pre-existing objects")
        report["written"] = stage(destination, records, body)
        report["registered"] = commit(destination, records)
    return report


def audit_snapshot(c, root, stamp, index, approval=None):
    """Validate every record and every file before connecting to a target."""
    manifest = root / "manifest.jsonl"
    if (
        not HEX.fullmatch(stamp)
        or not manifest.is_file()
        or manifest.absolute() != manifest.resolve()
        or index.exists()
        or index.is_symlink()
        or index.absolute() != index.resolve()
    ):
        raise TransferError("Manifest or private staging path is invalid")
    count = c.execute("SELECT count(*) FROM files").fetchone()[0]
    if not count:
        raise TransferError("Empty catalog")
    digest = hashlib.sha256()
    reviewed = set()
    with closing(sqlite3.connect(index)) as db:
        db.executescript("""
        CREATE TABLE pending(fingerprint TEXT PRIMARY KEY,sha TEXT NOT NULL,
          size INTEGER NOT NULL,mime TEXT,entry TEXT) WITHOUT ROWID;
        CREATE INDEX by_content ON pending(sha);
        """)
        with manifest.open("rb") as stream:
            line_count = 0
            while line := stream.readline(16385):
                if len(line) > 16384 or not line.endswith(b"\n") or line_count >= count:
                    raise TransferError("Invalid manifest line or count")
                digest.update(line)
                item = json.loads(line)
                r = checked_record(c, item)
                relative = wire_name(item["path"])
                payload = read_exact(root / "uploads", relative, item["size"])
                if r:
                    check_bytes(r, payload)
                    if approval and r.digest in approval.digests:
                        approval.prove(r, lambda _: payload)
                        reviewed.add(r.digest)
                elif hashlib.sha256(payload).hexdigest() != item["sha256"]:
                    raise TransferError("Quarantined bytes changed")
                try:
                    db.execute(
                        "INSERT INTO pending VALUES (?,?,?,?,?)",
                        (
                            encode_route(relative)[0].hex(),
                            item["sha256"],
                            item["size"],
                            r.mime if r else None,
                            json.dumps(asdict(r), separators=(",", ":")) if r else None,
                        ),
                    )
                except sqlite3.IntegrityError:
                    raise TransferError("Duplicate path in snapshot") from None
                line_count += 1
        if digest.hexdigest() != stamp or count != line_count:
            raise TransferError("Incomplete or altered snapshot")
        if approval and reviewed != approval.digests:
            raise TransferError("Approved objects not in this snapshot")
        if db.execute("""SELECT 1 FROM pending GROUP BY sha HAVING min(size)<>max(size)
                     OR min(mime)<>max(mime) OR (count(entry)>0 AND count(entry)<>count(*)) LIMIT 1""").fetchone():
            raise TransferError("Conflicting object metadata")
        quarantined, active_bytes = db.execute("""SELECT count(*)-count(entry),coalesce(sum(size)
             FILTER(WHERE entry IS NOT NULL),0) FROM pending""").fetchone()
        objects, total = db.execute("""SELECT count(*),coalesce(sum(size),0)
            FROM (SELECT sha,min(size) size FROM pending WHERE entry IS NOT NULL GROUP BY sha)""").fetchone()
        db.commit()
        return dict(
            paths=count,
            quarantined=quarantined,
            objects=objects,
            objectBytes=total,
            savedBytes=active_bytes - total,
            approved=len(reviewed),
        )


def read_snapshot(index):
    with closing(sqlite3.connect(index.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for (row,) in db.execute(
            "SELECT entry FROM pending WHERE entry IS NOT NULL ORDER BY sha,fingerprint"
        ):
            yield Record(**json.loads(row))


def snapshot(c, digest, stamp, target, approved, quarantine):
    if not HEX.fullmatch(stamp):
        raise TransferError("Use the SHA-256 of the exact manifest as the snapshot ID")
    root = DIR / "incoming" / stamp
    approval = None
    if approved:
        reviewed = DIR / "reviewed" / stamp
        approval = Approval.read(reviewed / "archive-approval.json", digest, reviewed / "restore")
    with TemporaryDirectory(dir=DIR) as private:
        index = Path(private) / "pending.sqlite"
        report = audit_snapshot(c, root, stamp, index, approval)
        if target:
            if report["quarantined"] and not quarantine:
                raise TransferError("Unsupported or empty images are on hold. Review them first.")
            report["written"] = report["registered"] = 0

            def source(r):
                return read_exact(root / "uploads", wire_name(r.path), r.size)

            records = read_snapshot(index)
            while batch := list(islice(records, 2000)):
                report["written"] += stage(target, batch, source, archive=approval)
                report["registered"] += commit(target, batch)
        return report


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["pilot", "snapshot"])
    parser.add_argument("--target", choices=["check", "disposable", "vultr"], default="check")
    parser.add_argument("--snapshot", default="")
    parser.add_argument("--approved", action="store_true")
    parser.add_argument(
        "--quarantine", action="store_true", help="Keep SVG and empty files out of the serving ledger"
    )
    args = parser.parse_args()
    path, digest = checked_catalog()
    target = None if args.target == "check" else Target(args.target)
    with closing(open_catalog(path)) as c:
        if args.mode == "pilot":
            if args.snapshot or args.approved or args.quarantine:
                parser.error("Pilot accepts no archive inputs")
            report = pilot(c, target)
        else:
            report = snapshot(c, digest, args.snapshot, target, args.approved, args.quarantine)
        print(json.dumps(dict(report, mode=args.mode, target=args.target), sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (TransferError, CatalogError) as err:
        sys.exit(str(err))
    except Exception:
        sys.exit("Import halted. Check the private input and target health.")
