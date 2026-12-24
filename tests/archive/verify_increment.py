"""Read each required attachment in an incremental capture through the private tunnel."""

import argparse
import hashlib
import sqlite3
import sys
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import unquote

from verify_media import revision

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from increment import inspect
from increment_evidence import uploads
from ingest import MAX, TYPES, recognized
from publication import ARCHIVE, require
from snapshot_diff import local
from target import TransferError


def check(links, *, extras=()):
    supplemental = {r.fingerprint: r for r in extras}
    links = dict(links)
    for key, r in supplemental.items():
        require(links.setdefault(key, r.path) == r.path, "Different supplemental path")
    require(0 < len(links) <= 10000, "Unexpected media manifest")
    build = revision()
    ledger = local(ARCHIVE / "image-plan.sqlite")
    total = 0
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for key, wire in links.items():
            row = db.execute(
                "SELECT sha,bytes FROM progress WHERE id=?", (bytes.fromhex(key),)
            ).fetchone()
            if key in supplemental:
                require(row is None, "Unexpected baseline alias")
                image = supplemental[key]
                row = bytes.fromhex(image.digest), image.size
            require(row and 0 < row[1] <= MAX and len(row[0]) == 32, "Missing original digest")
            digest, size = row
            mime = TYPES[unquote(wire).rsplit(".", 1)[-1].lower()]
            with closing(HTTPConnection("127.0.0.1", 4280, timeout=25)) as conn:
                conn.request("GET", wire, headers={"Accept-Encoding": "identity"})
                res = conn.getresponse()
                h = res.headers
                require(
                    res.status == 200
                    and h.get("content-type") == mime
                    and h.get("etag") == '"' + digest.hex() + '"'
                    and h.get("content-length") == str(size)
                    and "no-store" in h.get("cache-control", "")
                    and "noindex" in h.get("x-robots-tag", ""),
                    "Missing or different private file",
                )
                body = res.read(size + 1)
                require(
                    len(body) == size
                    and recognized(body, mime)
                    and hashlib.sha256(body).digest() == digest,
                    "Attachment bytes differ from source",
                )
                total += size
    require(revision() == build, "Private deployment changed during readback")
    print(
        "Private HTTP 200,",
        len(links),
        "original URLs,",
        total,
        "bytes, MIME, size, SHA-256 and ETag OK",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture")
    parser.add_argument("--proof")
    args = parser.parse_args()
    *_, links = inspect(args.capture, args.proof)
    check(links, extras=uploads(ARCHIVE / "increments" / args.capture))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TransferError, ValueError, OSError, HTTPException, sqlite3.Error) as exc:
        sys.exit(str(exc) if isinstance(exc, TransferError) else "Unable to check private files")
