"""Build a non-serving, offline destination catalog. No SSH, no URLs fetched."""

from collections import defaultdict
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unicodedata
from urllib.parse import quote

BASE = Path(__file__).resolve().parents[2]
CACHE = BASE / ".local"
SOURCE = CACHE / "dev/storage"
DEST = CACHE / "dev/transfer"
EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif", "avif", "tiff", "tif", "svg"}
MOUNT = "/wp-content/uploads/"


class CatalogError(Exception):
    pass


def encode_route(raw):
    """Raw relative path from the snapshot. Normalize for lookup only, not on the wire."""
    if (
        not isinstance(raw, str)
        or len(raw.encode()) > 1024
        or not re.fullmatch(r"20[0-9]{2}/(?:0[1-9]|1[0-2])/[^/]+", raw)
        or raw.split("/")[-1].startswith(".")
        or ".env" in raw.casefold()
        or "\\" in raw
        or any(unicodedata.category(c) == "Cc" for c in raw)
        or raw.rsplit(".", 1)[-1].lower() not in EXTENSIONS
    ):
        raise CatalogError("Invalid image filename")
    return hashlib.sha256(unicodedata.normalize("NFC", raw).encode()).digest(), MOUNT + quote(
        raw, safe="/-_.~"
    )


def classify(non_original, hold, owners, review):
    if hold:
        return "hold"
    if not non_original:
        return "original"
    if owners and owners <= review:
        return "review"
    return "keep"


def create(p):
    if p.exists() or p.is_symlink():
        raise CatalogError("Catalog already exists")
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    c.executescript("""
    PRAGMA user_version=1;
    PRAGMA temp_store=MEMORY;
    CREATE TABLE files(
      id BLOB PRIMARY KEY CHECK(length(id)=32), bytes INTEGER NOT NULL CHECK(bytes>=0),
      digest BLOB CHECK(digest IS NULL OR length(digest)=32),
      ext TEXT NOT NULL, proposal TEXT NOT NULL CHECK(proposal IN ('keep','review','original','hold')),
      owners TEXT NOT NULL
    ) WITHOUT ROWID;
    """)
    return c


def insert(c, k, size, sha, ext, proposal, owners):
    if ext not in EXTENSIONS:
        raise CatalogError("Unclassified extension")
    c.execute(
        "INSERT INTO files VALUES(?,?,?,?,?,?)",
        (k, size, sha, ext, proposal, json.dumps(owners, separators=(",", ":"))),
    )


def finalize(c):
    # Singletons without a source hash have a distinct opaque identity per path.
    # They acquire a real content hash while reading the immutable transfer snapshot.
    c.executescript("""
    CREATE INDEX file_digests ON files(digest) WHERE digest IS NOT NULL;
    CREATE TABLE objects(
      digest BLOB PRIMARY KEY, bytes INTEGER NOT NULL, paths INTEGER NOT NULL, policy TEXT NOT NULL
    ) WITHOUT ROWID;
    INSERT INTO objects SELECT digest,min(bytes),count(*),
      CASE WHEN max(proposal IN ('keep','hold')) THEN 'keep'
           WHEN max(proposal='review') THEN 'review' ELSE 'original' END
      FROM files WHERE digest IS NOT NULL GROUP BY digest;
    """)
    if c.execute(
        "SELECT 1 FROM files f JOIN objects o USING(digest) WHERE f.bytes<>o.bytes LIMIT 1"
    ).fetchone():
        raise CatalogError("Hash group contains conflicting lengths")
    if c.execute(
        "SELECT 1 FROM files GROUP BY bytes HAVING bytes>0 AND count(*)>1 AND count(digest)<>count(*) LIMIT 1"
    ).fetchone():
        raise CatalogError("Missing hash in possible duplicate group")
    c.commit()


def summary(c):
    files, n, hashes, empty = c.execute(
        "SELECT count(*),sum(bytes),count(digest),sum(bytes=0) FROM files"
    ).fetchone()
    duplicates, extra = c.execute(
        "SELECT coalesce(sum(paths-1),0),coalesce(sum((paths-1)*bytes),0) FROM objects"
    ).fetchone()
    outside = c.execute(
        """SELECT coalesce(sum(bytes),0) FROM objects WHERE policy<>'keep'"""
    ).fetchone()[0]
    singleton = c.execute(
        "SELECT coalesce(sum(bytes),0) FROM files WHERE digest IS NULL AND proposal IN ('original','review')"
    ).fetchone()[0]
    standalone = c.execute(
        "SELECT coalesce(sum(bytes),0) FROM objects WHERE digest IN (SELECT digest FROM files WHERE proposal IN ('original','review'))"
    ).fetchone()[0]
    return dict(
        files=files,
        bytes=n,
        hashes=hashes,
        empty=empty,
        duplicates=duplicates,
        dedupBytes=extra,
        offloadBytes=outside + singleton,
        reviewArchiveBytes=standalone + singleton,
        hotOnlyBytes=n - extra,
        hotAfterReviewBytes=n - extra - outside - singleton,
    )


def lookup(c, key):
    row = c.execute(
        """SELECT f.*,coalesce(o.policy,f.proposal) AS object_policy
            FROM files f LEFT JOIN objects o USING(digest) WHERE id=?""",
        (key,),
    ).fetchone()
    if row is None:
        raise CatalogError("Path outside snapshot")
    return row


def open_catalog(p):
    if not p.is_file() or p.resolve() != p.absolute() or p.suffix != ".sqlite":
        raise CatalogError("Invalid catalog location")
    db = sqlite3.connect(p.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise CatalogError("Catalog format mismatch")
    return db


def rows(p):
    opener = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rt", encoding="ascii") as source:
        for line in source:
            yield line.rstrip("\r\n").split("\t")


def build(c):
    with (SOURCE / "review.tsv").open() as review:
        labels = {
            int(r["attachment_id"]): set(r["class"].split(","))
            for r in csv.DictReader(review, delimiter="\t")
        }
    strict = {i for i, t in labels.items() if "unattached_90d" in t}
    hold = {i for i, t in labels.items() if "hold_family" in t}
    memberships = defaultdict(list)
    original = set()
    for i, k, kind, w, h in rows(CACHE / "analysis/refs.tsv"):
        memberships[k].append([int(i), kind, int(w or 0), int(h or 0)])
    for row in rows(SOURCE / "references.tsv.gz"):
        if row[0] != "A" or row[4] != "1":
            continue
        i = int(row[1])
        full = row[6]
        if all(m[0] != i for m in memberships[full]):
            memberships[full].append([i, "attached", 0, 0])
        if "eligible_original" in labels.get(i, ()):
            original.add(row[7])
    if "-" in original:
        raise CatalogError("Unresolved original in review ledger")
    for k, n, _, _, links, _, ext, role, base, _, sha in rows(SOURCE / "files.tsv.gz"):
        if ext == "other":
            continue
        if int(links) != 1:
            raise CatalogError("Review hardlinked files first")
        links_for_path = memberships.get(k, [])
        if role == "sidecar":
            links_for_path = links_for_path + [
                [i, "webp:" + kind, w, h] for i, kind, w, h in memberships.get(base, [])
            ]
        ids = {v[0] for v in links_for_path}
        mark = classify(
            k not in original and base not in original,
            not int(n) or bool(ids & hold) or ext == "svg",
            ids,
            strict,
        )
        insert(
            c,
            bytes.fromhex(k),
            int(n),
            None if sha == "-" else bytes.fromhex(sha),
            ext,
            mark,
            links_for_path,
        )
    finalize(c)
    result = summary(c)
    audit = json.loads((SOURCE / "report.json").read_bytes())
    expected = dict(
        files=audit["images"]["files"],
        bytes=audit["images"]["bytes"],
        hashes=audit["hashChecks"]["files"],
        empty=audit["zeroBytes"],
        duplicates=audit["duplicates"]["extraPaths"],
        dedupBytes=audit["duplicates"]["bytes"],
        hotOnlyBytes=audit["simple"][0]["activeBytes"],
        hotAfterReviewBytes=audit["simple"][2]["activeBytes"],
    )
    if not expected.items() <= result.items():
        raise CatalogError("Review counts no longer reconcile")
    return result


def main():
    os.umask(0o077)
    DEST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DEST) as temp:
        output = Path(temp) / "catalog.sqlite"
        c = create(output)
        try:
            r = build(c)
            if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise CatalogError("Catalog integrity error")
        finally:
            c.close()
        with output.open("rb") as f:
            checksum = hashlib.file_digest(f, "sha256").hexdigest()
        target = DEST / ("catalog-" + checksum + ".sqlite")
        if not target.exists():
            output.rename(target)
        with target.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != checksum:
                raise CatalogError("Stored catalog changed")
        metadata = Path(temp) / "metadata.json"
        metadata.write_text(json.dumps({"catalog": checksum, "report": r}, indent=2) + "\n")
        metadata.replace(DEST / "metadata.json")
        print(json.dumps(r))


if __name__ == "__main__":
    try:
        main()
    except CatalogError as e:
        sys.exit(str(e))
