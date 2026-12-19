"""Read the previously saved sitemap files. Never fetch an original site resource."""

import argparse
from contextlib import closing
from datetime import datetime
import gzip
import json
import sqlite3
import sys
from xml.etree import ElementTree as XML
from catalog import encode_route, CatalogError
from target import BASE, Target, TransferError, checked_catalog
from ingest import apply, wire_name

ORIGIN = "https://econmingle.com"
ARCHIVE = BASE / ".local/dev/archive"
SAVED = BASE / ".local/http"


def snapshot():
    with gzip.open(ARCHIVE / "posts.jsonl.gz") as src:
        posts = {}
        for raw in src:
            post = json.loads(raw)
            key = post["path"]
            if key in posts:
                raise TransferError("Duplicate article in the local snapshot")
            posts[key] = dict(
                id=post["id"],
                digest=post["hash"],
                published=post["published"],
                modified=post["modified"],
            )
    order = sorted(
        posts,
        key=lambda path: (datetime.fromisoformat(posts[path]["modified"]), posts[path]["id"]),
        reverse=True,
    )
    index = XML.parse(SAVED / "sitemap_index.xml").getroot()
    names = [
        elem.findtext("{*}loc")
        for elem in index
        if elem.findtext("{*}loc", "").startswith(ORIGIN + "/post-sitemap")
    ]
    if names != [f"{ORIGIN}/post-sitemap{i}.xml" for i in range(1, (len(order) + 200) // 201 + 1)]:
        raise TransferError("Sitemap index missing an article shard")
    rows = []
    addresses = set()
    for n in range(1, len(names) + 1):
        shard = list(XML.parse(SAVED / f"post-sitemap{n}.xml").getroot())
        if n == 1 and shard.pop(0).findtext("{*}loc") != ORIGIN + "/":
            raise TransferError("Missing canonical home")
        paths = order[(n - 1) * 201 : n * 201]
        for path, elem in zip(paths, shard, strict=True):
            p = posts[path]
            if elem.findtext("{*}loc") != ORIGIN + path or datetime.fromisoformat(
                elem.findtext("{*}lastmod")
            ) != max(datetime.fromisoformat(p["published"]), datetime.fromisoformat(p["modified"])):
                raise TransferError("Unexpected canonical, order or modification date")
            images = []
            keys = []
            for image in elem.findall("{*}image"):
                url = image.findtext("{*}loc", "")
                if not url.startswith(ORIGIN + "/wp-content/uploads/"):
                    raise TransferError("External sitemap image")
                address = url.removeprefix(ORIGIN)
                raw = wire_name(address)
                fingerprint, _ = encode_route(raw)
                images.append(address)
                keys.append(fingerprint.hex())
                addresses.add(fingerprint)
            rows.append(dict(**p, path=path, images=images, keys=keys))
    db, _ = checked_catalog()
    with closing(sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)) as plan:
        plan.execute("PRAGMA trusted_schema=OFF")
        for key in addresses:
            match = plan.execute("SELECT proposal,bytes,ext FROM files WHERE id=?", (key,)).fetchone()
            if not match or match[0] != "keep" or match[1] <= 0 or match[2] == "svg":
                raise TransferError("An indexed image must have a local, retained catalog entry")
    return rows


def sample(rows):
    original = json.loads((ARCHIVE.parent / "sample/normalized.json").read_bytes())["articles"]
    small = {a["id"]: a for a in original}
    selected = [r for r in rows if r["id"] in small]
    if len(selected) != len(original) or any(
        small[r["id"]]["hash"] != r["digest"] or small[r["id"]]["path"] != r["path"] for r in selected
    ):
        raise TransferError("Sample identity or article contents have changed")
    return selected


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("sample", "archive"))
    cli.add_argument("--target", default="check", choices=("check", "disposable", "vultr"))
    args = cli.parse_args()
    rows = snapshot()
    if args.mode == "sample":
        rows = sample(rows)
    stats = dict(
        articles=len(rows),
        images=sum(len(r["images"]) for r in rows),
        unique=len({k for r in rows for k in r["keys"]}),
    )
    if args.target != "check":
        stats["inserted"] = apply(Target(args.target), "sitemaps.sql", rows)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (CatalogError, TransferError) as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Could not match the offline XML to the article snapshot.")
