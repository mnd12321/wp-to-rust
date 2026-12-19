"""Translate the small, fixed set of legacy layout blocks to typed text and image data.

No fetching of arbitrary URLs or markup transfer. External dimensions come from
archived response headers. Local files must exist at their public alias and be
checked on the private tunnel, including the two original attachment GUIDs.
"""

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from html.parser import HTMLParser
from http.client import HTTPConnection
from urllib.parse import quote, unquote, urlsplit

from catalog import MOUNT, encode_route
from ingest import TYPES, apply, recognized
from publication import ARCHIVE, posts, require
from review import manifest
from target import Target, TransferError

SKIP = {"id-conflict", "video", "embed"}


class Figure(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.parts = []
        self.text = []
        self.waiting = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        allowed = {"figure", "img", "figcaption", "p"}
        require(tag in allowed and not self.text, "Unexpected layout element")
        if tag == "img":
            require(
                self.stack and self.stack[-1] == "figure" and not self.waiting, "Misplaced photograph"
            )
            self.parts.append(dict(type="photo", original=attrs["src"], alt=attrs.get("alt", "")))
            self.waiting = True
            return
        if tag == "figcaption":
            require(self.waiting, "Missing image for caption")
        self.stack.append(tag)

    def handle_data(self, text):
        if text.strip():
            require(self.stack and self.stack[-1] in ("figcaption", "p"), "Unexpected loose text")
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag == "img":
            return
        require(self.stack and self.stack.pop() == tag, "Unbalanced figure markup")
        value = "".join(self.text).strip()
        self.text = []
        if tag == "p":
            require(value and len(value) <= 12000, "Invalid layout paragraph")
            self.parts.append(dict(type="text", body=value))
        elif tag == "figcaption":
            require(value and self.waiting, "Empty figure caption")
            self.parts[-1]["caption"] = value
            self.waiting = False

    def read(self, source):
        self.feed(source)
        self.close()
        require(
            not self.stack and not self.waiting and 1 <= len(self.parts) <= 16, "Incomplete layout block"
        )
        return self.parts


def read_binary(path, size, sha):
    require(path.startswith(MOUNT) and 0 < size <= 64 * 1024 * 1024, "Invalid local proof")
    with closing(HTTPConnection("127.0.0.1", 4280, timeout=25)) as c:
        c.request("GET", path)
        reply = c.getresponse()
        require(
            reply.status == 200
            and "noindex" in reply.headers.get("x-robots-tag", "")
            and reply.headers.get("etag") == '"' + sha.hex() + '"',
            "Unexpected image response",
        )
        data = reply.read(size + 1)
        mime = reply.headers["content-type"]
    require(
        len(data) == size and hashlib.sha256(data).digest() == sha and recognized(data, mime),
        "Image hash or type mismatch",
    )
    fmt = {"image/jpeg": "jpeg_pipe", "image/png": "png_pipe", "image/webp": "webp_pipe"}.get(mime)
    require(fmt is not None, "Unrecognized display format")
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            fmt,
            "-i",
            "pipe:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
        ],
        input=data,
        capture_output=True,
        timeout=15,
    )
    require(probe.returncode == 0, "Cannot read pixel dimensions")
    (s,) = json.loads(probe.stdout)["streams"]
    w, h = s["width"], s["height"]
    require(0 < w <= 16384 and 0 < h <= 16384 and w * h <= 48000000, "Invalid pixel dimensions")
    check = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-protocol_whitelist",
            "pipe",
            "-f",
            fmt,
            "-i",
            "pipe:0",
            "-f",
            "null",
            "-",
        ],
        input=data,
        capture_output=True,
        timeout=20,
    )
    require(not check.returncode, "Image does not decode")
    return mime, w, h


def inspect(photo, issue, remote, pairs, db, read):
    original = photo["original"]
    url = urlsplit(original)
    require(
        url.scheme == "https"
        and not url.query
        and not url.fragment
        and not re.search(r'[\s<>"\\]', original)
        and url.path.startswith(MOUNT),
        "Invalid picture origin",
    )
    require(not issue["url"] or original == issue["url"], "Picture URL changed")
    name = unquote(url.path.removeprefix(MOUNT))
    key, wire = encode_route(name)
    require(quote(url.path, safe="/%") == wire, "Path spelling changed")
    ext = name.rsplit(".", 1)[-1].lower()
    if issue["reason"] == "external":
        require(url.netloc == "car.withnews.kr", "Unknown external origin")
        receipt = remote[hashlib.sha256(original.encode()).hexdigest()]
        require(
            receipt["status"] in [200, 206]
            and datetime.fromisoformat(receipt["observed"]).tzinfo
            and receipt["mime"] == TYPES[ext]
            and 0 < receipt["width"] <= 16384
            and 0 < receipt["height"] <= 16384,
            "External dimension evidence is incomplete",
        )
        photo.update(
            src=original, width=receipt["width"], height=receipt["height"], observed=receipt["observed"]
        )
        return
    require(url.netloc == "econmingle.com", "Unknown local origin")
    photo["src"] = wire
    target = key
    pair = None
    if issue["reason"] == "known-404":
        pair = pairs.get(original)
        require(
            pair
            and pair["article"] == issue["article"]
            and pair["asset"] == issue["stated"]
            and pair["guidMatches"]
            and name.endswith(".png")
            and pair["source"] == name.removesuffix(".png") + "-scaled.png"
            and not db.execute("SELECT 1 FROM paths WHERE id=?", (key,)).fetchone(),
            "Unknown repair",
        )
        target, wire = encode_route(pair["source"])
        require(
            db.execute(
                "SELECT w,h FROM owners WHERE id=? AND attachment=? AND kind='full'",
                (target, pair["asset"]),
            ).fetchall()
            == [(pair["width"], pair["height"])],
            "Broken original attachment link",
        )
    row = db.execute(
        "SELECT g.sha,g.bytes FROM progress g JOIN paths p USING(id) WHERE g.id=? AND g.committed=1 AND p.wire=?",
        (target, wire),
    ).fetchone()
    require(row is not None, "Local photograph is not transferred yet")
    sha, size = row
    mime, w, h = read(wire, size, sha)
    require(
        mime == TYPES[ext] and (not pair or (w, h) == (pair["width"], pair["height"])),
        "Size or format drift",
    )
    photo.update(width=w, height=h, key=key.hex(), target=target.hex(), digest=sha.hex())


def prepare(read=read_binary):
    by_id = defaultdict(list)
    for issue in manifest():
        if issue["reason"] not in SKIP:
            by_id[issue["article"]].append(issue)
    remote = {
        r["id"]: r
        for r in map(json.loads, (ARCHIVE / "external-dimensions.jsonl").read_bytes().splitlines())
    }
    pairs = {r["url"]: r for r in json.loads((ARCHIVE / "verified-scaled-pairs.json").read_bytes())}
    require(len(remote) == 100 and len(pairs) == 2, "Unexpected exception inventory")
    records = []
    count = Counter()
    with closing(
        sqlite3.connect((ARCHIVE / "image-plan.sqlite").as_uri() + "?mode=ro", uri=True, timeout=60)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for p in posts():
            for item in by_id.pop(p["id"], []):
                raw = p["source"][item["number"] - 1]
                parts = Figure().read(raw)
                for part in parts:
                    if part["type"] == "photo":
                        inspect(part, item, remote, pairs, db, read)
                        count["remote" if "observed" in part else "local"] += 1
                    else:
                        count["paragraph"] += 1
                records.append(
                    dict(article=p["id"], number=item["number"], token=item["token"], parts=parts)
                )
    require(
        not by_id and len(records) == 130 and count == {"remote": 108, "local": 11, "paragraph": 15},
        "Unexpected layout totals",
    )
    print(
        "Verified", len(records), "source blocks and", dict(count), "including two scaled image repairs"
    )
    return records


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--target", choices=["vultr"])
    args = cli.parse_args()
    records = prepare()
    if args.target:
        print("New layout records", apply(Target(args.target), "figures.sql", records))


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        raise SystemExit(str(exc))
