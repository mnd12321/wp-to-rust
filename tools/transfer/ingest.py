"""Immutable transfer primitives. Content validation precedes any route registration."""

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote
from catalog import encode_route, MOUNT
from target import TransferError

MAX = 64 * 1024 * 1024
HEX = re.compile("[0-9a-f]{64}")
TYPES = {
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "png": "image/png",
    "gif": "image/gif",
    "avif": "image/avif",
    "tif": "image/tiff",
    "tiff": "image/tiff",
}


# SVG must be inspected offline before opening inline, including under image/svg+xml.
def recognized(data, mime):
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return data[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    if mime == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime == "image/gif":
        return data[:6] in (b"GIF87a", b"GIF89a")
    if mime == "image/avif":
        return data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis")
    if mime == "image/tiff":
        return data[:4] in (b"II*\0", b"MM\0*")
    return False


def wire_name(path):
    if (
        not path.startswith(MOUNT)
        or len(path) > 4096
        or any(ch in path for ch in "?#\\")
        or not path.isascii()
        or re.search(r"%(?![0-9a-fA-F]{2})|%2f|%5c|[\x00-\x20\x7f]", path, re.I)
    ):
        raise TransferError("Expected a local, percent-encoded uploads URL")
    return unquote(path[len(MOUNT) :], errors="strict")


@dataclass
class Record:
    fingerprint: str
    path: str
    digest: str
    size: int
    mime: str
    owners: list
    action: str = "keep"
    key: str | None = None
    receipt: str | None = None

    @classmethod
    def create(cls, relative, digest, size, mime, owners, action="keep", wire=None):
        fingerprint, url = encode_route(relative)
        if wire is not None:
            if encode_route(wire_name(wire))[0] != fingerprint:
                raise TransferError("URL differs from source path")
            url = wire
        if (
            not HEX.fullmatch(digest)
            or type(size) != int
            or not 0 < size <= MAX
            or mime != TYPES.get(relative.rsplit(".", 1)[-1].lower())
            or not mime
            or action not in ("keep", "review", "original", "hold")
        ):
            raise TransferError("Invalid metadata or unsupported type")
        if any(
            type(i) != int
            or i <= 0
            or not re.fullmatch("[a-zA-Z0-9_:-]{1,80}", role)
            or type(w) != int
            or type(h) != int
            or min(w, h) < 0
            for i, role, w, h in owners
        ):
            raise TransferError("Invalid attachment reference")
        return cls(fingerprint.hex(), url, digest, size, mime, owners, action)


def check_bytes(r, body):
    if (
        len(body) != r.size
        or hashlib.sha256(body).hexdigest() != r.digest
        or not recognized(body, r.mime)
    ):
        raise TransferError("Input size, signature or digest mismatch")


def existing(target, unique):
    if not unique or any(not HEX.fullmatch(k) for k in unique):
        raise TransferError("Invalid batch")
    keys = ",".join("'" + k + "'" for k in unique)
    # The bytes of an existing encoded upload may differ from its input name.
    result = target.sql(f"""SELECT DISTINCT ON (sha256) sha256,byte_count,object_key,coalesce(w.manifest,'')
       FROM media_objects o LEFT JOIN wp_offloaded w USING(object_key)
       WHERE sha256 IN ({keys}) ORDER BY sha256,(w.object_key IS NULL) DESC,object_key;""")
    indexed = {}
    for line in result.splitlines():
        sha, n, key, receipt = line.split("|")
        if (
            not re.fullmatch("[0-9a-f]{64}-(full|thumb|wp)", key)
            or sha not in unique
            or int(n) != unique[sha].size
        ):
            raise TransferError("Inconsistent object registry")
        indexed[sha] = (key, receipt or None)
    return indexed


def stage(target, records, source, *, archive=None):
    """Install immutable bytes only. Failure leaves no new URL or editor record."""
    if not 0 < len(records) <= 5000:
        raise TransferError("Batch size must be 1..5000")
    unique = {}
    names = set()
    for r in records:
        if r.fingerprint in names:
            raise TransferError("A path occurs twice")
        names.add(r.fingerprint)
        r.key = None
        r.receipt = None
        first = unique.setdefault(r.digest, r)
        if r.size != first.size or r.mime != first.mime:
            raise TransferError("Contradictory object metadata")
    found = existing(target, unique)
    count = 0
    done = {}
    with target.stream() as out:
        for sha, r in unique.items():
            key, receipt = found.get(sha, (sha + "-wp", None))
            if receipt is not None and (archive is None or not archive.permits(r, receipt)):
                raise TransferError("Archived object needs its original release approval")
            if archive is not None and (sha not in found or receipt is not None):
                receipt = archive.prove(r, source)
            if receipt and (not HEX.fullmatch(receipt) or key != sha + "-wp"):
                raise TransferError("Invalid external receipt")
            mode = "vault" if receipt else "verify" if sha in found else "write"
            if mode == "write":
                body = source(r)
                check_bytes(r, body)
                count += 1
            out.write(f"{mode} {key} {sha} {r.size}\n".encode("ascii"))
            if mode == "write":
                out.write(body)
            done[sha] = key, receipt
        out.write(b"end\n")
    for r in records:
        r.key, r.receipt = done[r.digest]
        if r.receipt and r.action not in ("review", "original"):
            raise TransferError("Active alias must stay local")
    return count


def bind_rows(template, payload):
    sql = Path(__file__).with_name(template).read_text()
    encoded = "\n".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf8").hex()
        for row in payload
    )
    if not encoded:
        raise TransferError("Nothing to register")
    if sql.count("__ROWS__") != 1:
        raise TransferError("Unexpected import template")
    return sql.replace("__ROWS__", encoded)


def apply(target, template, payload):
    return int(target.sql(bind_rows(template, payload)))


def commit(target, records):
    if any(r.key is None for r in records):
        raise TransferError("Verify all objects first")
    return apply(target, "routes.sql", [asdict(r) for r in records])


def media_payload(assets):
    data = []
    for row in assets:
        identity = row["id"]
        if type(identity) != int or not 0 < identity < 200000000:
            raise TransferError("Attachment outside the reserved WP namespace")
        raw = wire_name(row["path"])
        encode_route(raw)
        encode_route(wire_name(row["thumb"]))
        fields = {k: row.get(k) or "" for k in ("caption", "alt", "credit", "description")}
        if any(not isinstance(v, str) or "\x00" in v for v in fields.values()):
            raise TransferError("Invalid attachment text")
        data.append(
            dict(
                **fields,
                id=identity,
                filename=raw.rsplit("/", 1)[1],
                width=row["width"],
                height=row["height"],
                path=row["path"],
                thumb=row["thumb"],
                created=row["created"],
            )
        )
    return data


def load_media(target, assets):
    return apply(target, "assets.sql", media_payload(assets))
