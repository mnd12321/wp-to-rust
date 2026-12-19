"""Sealed offline import for the tiny historical icon set and original zero-length response.
Never accept SVG or a zero-length file from a browser or the normal image importer.
"""

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET

from approval import read_exact
from catalog import encode_route
from ingest import apply
from target import Target, TransferError, checked_catalog

BASE = Path(__file__).resolve().parents[2] / ".local/dev/archive"
DECL = b'<?xml version="1.0" encoding="iso-8859-1"?>'
DOCTYPE = (
    b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
)
SHAPES = {
    "svg": {
        "width",
        "height",
        "viewBox",
        "version",
        "fill",
        "id",
        "{http://www.w3.org/XML/1998/namespace}space",
    },
    "g": {"id", "clip-path"},
    "path": {"d", "fill"},
    "defs": set(),
    "clipPath": {"id"},
    "rect": {"width", "height", "fill"},
}
NUMBER = r"[0-9]{1,4}(?:\.[0-9]{1,6})?"
NAME = r"[a-zA-Z][0-9a-zA-Z_-]{0,63}"
VALUES = {
    "width": NUMBER + "(?:px)?",
    "height": NUMBER + "(?:px)?",
    "viewBox": " ".join([NUMBER] * 4),
    "version": r"1\.1",
    "id": NAME,
    "fill": r"(?:none|white|#[0-9a-fA-F]{6})",
    "d": r"[mMlLhHvVcCsSqQtTaAzZeE0-9 +\t\n\r,.-]+",
    "{http://www.w3.org/XML/1998/namespace}space": "preserve",
    "clip-path": r"url\(#" + NAME + r"\)",
}
NS = "{http://www.w3.org/2000/svg}"


def guard(ok):
    if not ok:
        raise TransferError("Historical static object needs manual review")


def validate(body):
    guard(1 <= len(body) <= 8192 and body.isascii())
    data = body.removeprefix(DECL).replace(DOCTYPE, b"", 1)
    data = re.sub(rb"<!--[^<>]*?-->", b"", data)
    guard(b"<!" not in data and b"<?" not in data and b"&" not in data)
    try:
        doc = ET.fromstring(data)
    except ET.ParseError as err:
        raise TransferError("Malformed icon") from err
    guard(doc.tag == NS + "svg" and len(list(doc.iter())) <= 32)
    refs, ids = set(), set()
    for elem in doc.iter():
        name = elem.tag.removeprefix(NS)
        guard(elem.tag.startswith(NS) and name in SHAPES)
        guard(not (elem.text or "").strip() and not (elem.tail or "").strip())
        for key, value in elem.attrib.items():
            guard(key in SHAPES[name] and re.fullmatch(VALUES[key], value))
            if key == "clip-path":
                refs.add(value[5:-1])
        if name == "clipPath":
            guard("id" in elem.attrib and elem.attrib["id"] not in ids)
            ids.add(elem.attrib["id"])
    guard(refs <= ids and doc.find(".//" + NS + "path") is not None)


def record(filename, body, owners):
    key, url = encode_route(filename)
    if filename.lower().endswith(".svg"):
        validate(body)
        mime = "image/svg+xml"
    else:
        guard(not body and filename.lower().endswith(".png"))
        mime = "image/png"
    return dict(
        path=url,
        fingerprint=key.hex(),
        data=body.hex(),
        sha=hashlib.sha256(body).hexdigest(),
        mime=mime,
        owners=owners,
    )


def inventory():
    index = BASE / "image-plan.sqlite"
    guard(index.is_file() and index.resolve() == index)
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS src", (checked_catalog()[0].as_uri() + "?mode=ro&immutable=1",))
        rows = db.execute("""SELECT p.filename,p.wire,p.id,f.bytes,f.ext,f.owners,f.digest,f.proposal
             FROM paths p JOIN src.files f USING(id) WHERE f.ext='svg' OR f.bytes=0 ORDER BY p.id""").fetchall()
    guard(sorted(x[3] for x in rows) == [0, 486, 889, 1976])
    proofs = json.loads((BASE / "quarantine/verified.json").read_bytes())
    guard(len(proofs) == 4)
    result = []
    for filename, wire, key, size, ext, owners, digest, state in rows:
        guard(state == "hold" and ext in ["png", "svg"])
        body = read_exact(BASE / "quarantine", Path(key.hex() + ".raw"), size)
        r = record(filename, body, json.loads(owners))
        guard(key.hex() == r["fingerprint"] and wire == r["path"])
        guard(digest is None or digest.hex() == r["sha"])
        guard(proofs[key.hex()] == {"sha": r["sha"], "http": 200, "mime": r["mime"], "size": size})
        result.append(r)
    return result


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--target", choices=["disposable", "vultr"])
    flags = cli.parse_args()
    records = inventory()
    print("Three static icons and one historical empty PNG. Original addresses and responses verified.")
    if flags.target:
        n = apply(Target(flags.target), "artifacts.sql", records)
        print(n, "historical responses inserted")


if __name__ == "__main__":
    main()
