"""Offline registration of the publisher's evidenced embedded videos and one MP4."""

import argparse
import gzip
import html
import json
import re
import subprocess
import sys
from datetime import datetime
from hashlib import sha256
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as XML

from ingest import apply, encode_route
from target import BASE, Target, TransferError

SAVED = BASE / ".local/http"
ARCHIVE = BASE / ".local/dev/archive"
ORIGIN = "https://econmingle.com"


def require(condition):
    if not condition:
        raise TransferError("Video evidence does not match a published source block")


def movie():
    folder = ARCHIVE / "public"
    file = folder / "local-video.mp4"
    receipt = json.loads((folder / "local-video.receipt").read_text())
    require(
        file.is_file()
        and not file.is_symlink()
        and file.stat().st_size == receipt["length"]
        and 0 < receipt["length"] <= 67108864
    )
    raw = file.read_bytes()
    require(raw[4:8] == b"ftyp" and sha256(raw).hexdigest() == receipt["sha256"])
    require(
        re.fullmatch(
            r"https://econmingle\.com/wp-content/uploads/20[0-9]{2}/(?:0[1-9]|1[0-2])/[A-Za-z0-9_-]+\.mp4",
            receipt["route"],
        )
        is not None
    )
    result = subprocess.run(
        [
            "ffprobe",
            "-hide_banner",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,duration",
            "-of",
            "json",
            str(file),
        ],
        capture_output=True,
        timeout=20,
        check=True,
    )
    (stream,) = json.loads(result.stdout)["streams"]
    require(
        stream["codec_type"] == "video"
        and stream["codec_name"] == "h264"
        and 0 < float(stream["duration"]) <= 28800
    )
    require(0 < stream["width"] <= 8192 and 0 < stream["height"] <= 8192)
    return raw, dict(
        receipt,
        width=stream["width"],
        height=stream["height"],
        duration=round(float(stream["duration"])),
    )


def clip(row, node, file):
    meta = {v.tag.split("}")[-1]: v.text for v in node if not v.tag.endswith("}tag")}
    tags = [t.text for t in node.findall("{*}tag")]
    require(len(meta) + len(tags) == len(node) and 0 <= len(tags) <= 32)
    require(all(t.tag.startswith("{http://www.google.com/schemas/sitemap-video/1.1}") for t in node))
    require(meta["family_friendly"] == "yes" and meta["uploader"] == row["doc"]["author"])
    author = node.find("{*}uploader").attrib["info"]
    require(author.startswith(ORIGIN + "/author/") and author.endswith("/"))
    image = meta["thumbnail_loc"]
    require(image.startswith(ORIGIN + "/wp-content/uploads/"))
    photo = unquote(image.removeprefix(ORIGIN + "/wp-content/uploads/"), errors="strict")
    digest, wire = encode_route(photo)
    require(image.removeprefix(ORIGIN) in {wire, unquote(wire)})
    require(meta["title"] and len(meta["title"]) <= 256 and 1 <= len(meta["description"]) <= 2048)
    local = "content_loc" in meta
    require(local != ("player_loc" in meta))
    kind = "wp:video" if local else "wp:embed"
    ((pos, src),) = [(i, block) for i, block in enumerate(row["source"]) if "<!-- " + kind in block]
    block = row["doc"]["blocks"][pos]
    key = sha256(f"{row['id']}/{pos}/{src}".encode()).hexdigest()
    require(block["kind"] == "legacy" and block["sourceKey"] == key)
    (caption,) = re.findall(r"<figcaption\b[^>]*>(.*?)</figcaption>", src, re.DOTALL)
    caption = html.unescape(re.sub("<[^>]+>", "", caption)).strip()
    if local:
        require(meta["content_loc"] == file["route"] and f'src="{file["route"]}"' in src)
        width, height = file["width"], file["height"]
    else:
        match = re.fullmatch(r"https://www\.youtube\.com/embed/([a-zA-Z0-9_-]{11})", meta["player_loc"])
        require(match and "https://www.youtube.com/watch?v=" + match[1] in src)
        require(
            1 <= int(meta["duration"]) <= 28800
            and datetime.fromisoformat(meta["publication_date"]).utcoffset() is not None
        )
        width, height = 16, 9
    keys = {"title", "description", "thumbnail_loc", "family_friendly", "uploader"}
    require(
        set(meta)
        == keys.union({"content_loc"} if local else {"player_loc", "duration", "publication_date"})
    )
    info = {
        "title": meta["title"],
        "description": meta["description"],
        "poster": image.removeprefix(ORIGIN),
        "link": meta.get("player_loc", meta.get("content_loc")),
        "caption": caption,
        "width": width,
        "height": height,
        "duration": int(meta.get("duration", file["duration"])),
        "date": meta.get("publication_date"),
        "author": meta["uploader"],
        "profile": author,
        "tags": tags,
    }
    return {
        "id": row["id"],
        "path": row["path"],
        "token": key,
        "source": sha256(src.encode()).hexdigest(),
        "poster": digest.hex(),
        "file": file["route"].removeprefix(ORIGIN) if local else None,
        "info": info,
    }


def extract():
    raw, meta = movie()
    items = list(XML.parse(SAVED / "video-sitemap.xml").getroot())
    require(len(items) == 3)
    records = {item.findtext("{*}loc"): item.find("{*}video") for item in items}
    result = []
    with gzip.open(ARCHIVE / "posts.jsonl.gz", "rt") as f:
        for line in f:
            if "wp:embed" not in line and "wp:video" not in line:
                continue
            row = json.loads(line)
            node = records.pop(ORIGIN + row["path"])
            result.append(clip(row, node, meta))
    require(not records and len(result) == 3 and sum(bool(k["file"]) for k in result) == 1)
    return {
        "videos": result,
        "file": {"path": urlsplit(meta["route"]).path, "sha": meta["sha256"], "bytes": meta["length"]},
    }, raw


def install(target):
    data, raw = extract()
    print("Three source blocks, poster paths, attributions and MP4 content verified")
    if target:
        key = data["file"]["sha"]
        with target.stream() as out:
            out.write(f"write {key}-wp {key} {len(raw)}\n".encode())
            out.write(raw)
            out.write(b"end\n")
        added = apply(target, "videos.sql", [data])
        require(
            json.loads(target.sql("SELECT jsonb_object_agg(token,info) FROM wp_videos"))
            == {v["token"]: v["info"] for v in data["videos"]}
        )
        print(f"Private video bindings added {added}. Readback verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["disposable", "vultr"])
    args = parser.parse_args()
    try:
        install(Target(args.target) if args.target else None)
    except Exception:
        sys.exit("Video import was not verified. Inspect local evidence and destination bindings.")
