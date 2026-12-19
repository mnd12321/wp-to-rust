"""Check archived social-image selections against ownership and the private target."""

import json
import re
import struct
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection

from catalog import lookup, open_catalog
from publication import require
from target import TransferError, checked_catalog


def intrinsic(picture, owners):
    width, height = picture["width"], picture["height"]
    if any(kind != "original" and (w, h) == (width, height) for _, kind, w, h in owners):
        return picture
    # Some WP 'large' files kept the same URL while the theme constrained
    # their display to 1024px. Never accept a guessed size or aspect ratio.
    matches = {
        (w, h)
        for ident, kind, w, h in owners
        if ident == picture["featured"]
        and kind == "large"
        and width == 1024
        and w > width
        and (2 * h * width + w) // (2 * w) == height
    }
    require(len(matches) == 1, "Unexplained social image size")
    w, h = matches.pop()
    return dict(picture, width=w, height=h, display=[width, height])


def resolve_images(rows):
    corrections = 0
    with closing(open_catalog(checked_catalog()[0])) as db:
        for record in rows:
            if not (p := record["picture"]):
                continue
            item = lookup(db, bytes.fromhex(p["key"]))
            require(item["proposal"] == "keep" and item["bytes"] > 0, "Absent or quarantined image")
            record["picture"] = intrinsic(p, json.loads(item["owners"]))
            corrections += int("display" in record["picture"])
    return corrections


def header_size(data, mime):
    if (
        mime == "image/png"
        and len(data) >= 24
        and data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    ):
        return struct.unpack(">II", data[16:24])
    if mime == "image/gif" and len(data) >= 10 and data.startswith((b"GIF87a", b"GIF89a")):
        return struct.unpack("<HH", data[6:10])
    raise TransferError("Unrecognized image. Inspect the file before correcting its size.")


def verify_images(target, rows):
    pending = {}
    for record in rows:
        if pic := record["picture"]:
            key = pic["key"]
            require(re.fullmatch("[0-9a-f]{64}", key), "Malformed file key")
            if key in pending:
                previous = pending[key]
                require(
                    all(pic[k] == previous[k] for k in ("wire", "width", "height")),
                    "Conflicting dimensions for one URL",
                )
            if key not in pending or "display" in pic:
                pending[key] = pic
    if not pending:
        return
    port = {"vultr": 4280, "disposable": 4281}[target.name]
    keys = ",".join("'" + key + "'" for key in pending)
    proof = target.sql(f"""BEGIN READ ONLY;
       SELECT json_build_array(r.path_hash,r.path,m.sha256,m.byte_count,r.mime)
       FROM wp_image_routes r JOIN media_objects m USING(object_key)
       WHERE r.action='keep' AND r.path_hash IN ({keys});
       ROLLBACK;""")
    with closing(HTTPConnection("127.0.0.1", port, timeout=30)) as client:
        for line in proof.splitlines():
            key, path, digest, size, mime = json.loads(line)
            pic = pending.pop(key)
            require(
                path == pic["wire"] and path.startswith("/wp-content/uploads/") and 0 < size <= 67108864,
                "URL or size mismatch",
            )
            client.request("GET", path)
            response = client.getresponse()
            body = response.read(size + 1)
            require(
                response.status == 200
                and response.getheader("Content-Type") == mime
                and len(body) == size
                and sha256(body).hexdigest() == digest
                and "noindex" in response.getheader("X-Robots-Tag", ""),
                "Private image proof failed",
            )
            if "display" in pic:
                require(
                    header_size(body, mime) == (pic["width"], pic["height"]), "Intrinsic size mismatch"
                )
    require(not pending, "Missing route for a sharing image")
