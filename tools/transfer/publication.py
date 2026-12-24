"""A verified, immutable public snapshot for importing into a private rehearsal.
Source content and captures live outside the public repository. No network reads.
"""

import gzip
import json
import re
import sys
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from html import unescape
from xml.etree import ElementTree as XML

from catalog import encode_route, open_catalog
from directory import TAG, build
from ingest import TYPES, wire_name
from sitemaps import ARCHIVE, ORIGIN, snapshot
from target import TransferError, checked_catalog

DELTA = ARCHIVE / "delta"
SAMPLE = ARCHIVE.parent / "sample/normalized.json"


def require(ok, reason):
    if not ok:
        raise TransferError(reason)


def digest(value):
    return sha256(value.encode()).hexdigest()


def read_lines(path):
    require(path.is_file() and not path.is_symlink(), "Missing or linked snapshot file")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def check_post(p):
    ident = p["id"]
    d = p["doc"]
    require(type(ident) is int and 0 < ident < 200000000, "Invalid legacy identifier")
    require(
        p["path"] == f"/{d['category']}/{d['slug']}/"
        and re.fullmatch(r"/[a-z]+/(?:[a-zA-Z0-9._~-]|%[a-fA-F0-9]{2})+/", p["path"]),
        "Invalid canonical path",
    )
    require(p["guid"] and d["author"] and d["title"], "Missing public identity")
    require(
        len(d["blocks"]) == len(p["source"]) and digest("".join(p["source"])) == p["hash"],
        "Source digest mismatch",
    )
    for i, (b, raw) in enumerate(zip(d["blocks"], p["source"], strict=True)):
        require(b["sourceKey"] == digest(f"{ident}/{i}/{raw}"), "Source block digest differs")
        if b["kind"] == "image":
            require(type(b["asset"]) is int and b["asset"] > 0, "Missing image attachment")
            if b.get("variant"):
                encode_route(wire_name(b["variant"]))
    for key in ("published", "modified"):
        require(datetime.fromisoformat(p[key]).utcoffset() is not None, "Missing time zone")


def posts():
    seen = set()
    paths = set()
    for folder in [ARCHIVE, DELTA]:
        count = 0
        for p in read_lines(folder / "posts.jsonl.gz"):
            check_post(p)
            require(p["id"] not in seen and p["path"] not in paths, "Duplicate post ID or path")
            seen.add(p["id"])
            paths.add(p["path"])
            count += 1
            yield p
        report = json.loads((folder / "result.json").read_bytes())
        require(not report["failures"] and count == report["articles"], "Incomplete article snapshot")


def delta_input():
    source = json.loads((ARCHIVE / "published-delta.json").read_bytes())
    require(len({p["id"] for p in source}) == len(source), "Duplicate incremental ID")
    for p in source:
        require(digest(p["body"]) == p["sha"], "Incremental post has changed")
    return source


def combined_directory():
    directory, stats = build(False)
    require(not stats["unconfirmed"], "Unknown byline")
    tags = {t["name"]: t["slug"] for t in directory if t["kind"] == "tag"}
    authors = {t["byline"] for t in directory if t["kind"] == "author"}
    for p in delta_input():
        require(p["author"] in authors, "New author requires separate public evidence")
        for t in p["terms"]:
            if t["kind"] != "post_tag":
                continue
            label = unescape(t["name"])
            slug = t["slug"]
            require(
                TAG.fullmatch(slug)
                and slug not in (".", "..")
                and 0 < len(label) <= 150
                and len(slug) <= 640,
                "Invalid incremental tag",
            )
            require(tags.get(label, slug) == slug, "Incremental tag changed address")
            if label not in tags:
                tags[label] = slug
                directory.append({"kind": "tag", "name": label, "slug": slug})
    require(len(set(tags.values())) == len(tags), "Conflicting tag slug")
    return directory


def combined_maps():
    prior = snapshot()
    by_path = {p["path"]: p for p in prior}
    ids = {p["id"] for p in prior}
    first = XML.parse(ARCHIVE / "public/feed-post-sitemap1.xml.xml").getroot()
    records = {item.findtext("{*}loc"): item for item in first}
    require(len(first) == len(records), "Duplicate URL in current first shard")
    delta = {p["id"]: p for p in delta_input()}
    for p in read_lines(DELTA / "posts.jsonl.gz"):
        check_post(p)
        source = delta.pop(p["id"])
        require(
            source["guid"] == p["guid"]
            and source["published"] == p["published"]
            and source["modified"] == p["modified"],
            "Incremental identity mismatch",
        )
        require(p["id"] not in ids and p["path"] not in by_path, "Increment may only add records")
        entry = records.get(ORIGIN + p["path"])
        require(entry is not None, "Missing incremental URL evidence")
        images = [x.text.removeprefix(ORIGIN) for x in entry.findall("{*}image/{*}loc")]
        keys = [encode_route(wire_name(x))[0].hex() for x in images]
        by_path[p["path"]] = {
            "id": p["id"],
            "digest": p["hash"],
            "path": p["path"],
            "published": p["published"],
            "modified": p["modified"],
            "images": images,
            "keys": keys,
        }
    require(not delta, "Missing normalized incremental posts")
    ordered = sorted(
        by_path.values(), key=lambda p: (datetime.fromisoformat(p["modified"]), p["id"]), reverse=True
    )
    require(first[0].findtext("{*}loc") == ORIGIN + "/", "First shard lacks homepage")
    for entry, row in zip(list(first)[1:], ordered[:201], strict=True):
        require(
            entry.findtext("{*}loc") == ORIGIN + row["path"]
            and datetime.fromisoformat(entry.findtext("{*}lastmod"))
            == max(datetime.fromisoformat(row[k]) for k in ("published", "modified"))
            and [x.text for x in entry.findall("{*}image/{*}loc")]
            == [ORIGIN + x for x in row["images"]],
            "Current sitemap no longer matches the protected snapshot",
        )
    return ordered


def media_rows(folders=(ARCHIVE, DELTA), *, extras=()):
    """Resolve original names by their normalized fingerprint, not an inferred size suffix."""
    wanted = {}
    for folder in folders:
        for m in read_lines(folder / "confirmed-attachments.jsonl.gz"):
            require(
                m["id"] not in wanted and type(m["id"]) is int and 0 < m["id"] < 200000000,
                "Duplicate or invalid attachment ID",
            )
            require(
                datetime.fromisoformat(m["created"]).utcoffset() is not None, "Missing media timestamp"
            )
            for k, limit in [("caption", 12000), ("alt", 2000), ("description", 2000)]:
                require(
                    len(m[k] or "") <= limit and "\0" not in (m[k] or ""),
                    "Attachment metadata cannot round-trip",
                )
            wanted[m["id"]] = m
    full = {}
    thumbs = {}

    def consider(key, ext, owners):
        for asset, role, w, h in owners:
            if asset not in wanted:
                continue
            if role == "full":
                require(asset not in full and min(w, h) > 0, "Conflicting main attachment")
                require(
                    TYPES[ext] == wanted[asset]["mime"]
                    and encode_route(wanted[asset]["file"])[0] == key,
                    "Attachment owner or media type changed",
                )
                full[asset] = (key, w, h)
            elif role != "original" and 140 <= w <= 600 and h > 0:
                score = abs(w - 320), -h, key
                if asset not in thumbs or score < thumbs[asset]:
                    thumbs[asset] = score

    with closing(open_catalog(checked_catalog()[0])) as catalog:
        for r in catalog.execute("SELECT id,ext,owners FROM files WHERE proposal='keep' AND bytes>0"):
            consider(r["id"], r["ext"], json.loads(r["owners"]))
    for record in extras:
        consider(
            bytes.fromhex(record.fingerprint), record.path.rsplit(".", 1)[-1].lower(), record.owners
        )
    require(full.keys() == wanted.keys(), "Incomplete attachment mapping")
    names = set(v[0] for v in full.values()) | {v[2] for v in thumbs.values()}
    wires = {
        bytes.fromhex(r.fingerprint): r.path for r in extras if bytes.fromhex(r.fingerprint) in names
    }
    for filename in read_lines(ARCHIVE / "upload-names-v1.jsonl.gz"):
        if filename.lower().endswith(".mp4"):
            continue
        key, wire = encode_route(filename)
        if key in names:
            require(key not in wires, "Multiple original names match a retained attachment")
            wires[key] = wire
    require(wires.keys() == names, "Missing original filenames")
    result = {}
    for k, m in wanted.items():
        key, width, height = full[k]
        thumb = thumbs[k][2] if k in thumbs else key
        result[k] = {
            "id": k,
            "width": width,
            "height": height,
            "path": wires[key],
            "thumb": wires[thumb],
            "alt": m["alt"] or "",
            "caption": m["caption"] or "",
            "created": m["created"],
            "description": m["description"] or "",
            "credit": "",
            "mime": m["mime"],
        }
    return result


def check():
    people = combined_directory()
    tags = {x["name"] for x in people if x["kind"] == "tag"}
    writers = {x["byline"] for x in people if x["kind"] == "author"}
    mapping = {p["id"]: p for p in combined_maps()}
    assets = media_rows()
    count = blocks = images = held = review = 0
    ids = set()
    hashes = set()
    for post in posts():
        entry = mapping.pop(post["id"])
        require(
            post["hash"] == entry["digest"] and post["path"] == entry["path"],
            "Unmatched article manifest",
        )
        d = post["doc"]
        require(d["author"] in writers and set(d["tags"]) <= tags, "Unmatched public author or tag")
        ids.update(b["asset"] for b in d["blocks"] if b["kind"] == "image")
        if d["featured"]:
            ids.add(d["featured"])
        hashes.update(entry["keys"])
        count += 1
        blocks += len(d["blocks"])
        images += len(entry["images"])
        held += post["hold"]
        review += post["searchReview"]
    require(not mapping and ids == assets.keys(), "Unexpected media or sitemap count")
    print(
        f"{count} articles, {blocks} blocks, {len(assets)} attachments, {images} map references ({len(hashes)} unique), {len(writers)} authors, {len(tags)} tags. Review flags: {held} content, {review} metadata."
    )


if __name__ == "__main__":
    try:
        check()
    except Exception:
        sys.exit("Cannot reconcile the protected publication snapshot")
