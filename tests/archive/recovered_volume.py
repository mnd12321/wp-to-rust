"""Offline recovery of one complete file tree and all published WordPress image URLs."""

import argparse
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / d) for d in ("tests/archive", "infra/vultr", "tools/transfer")]
import library_recovery as archive
from candidate_trial import (
    RELEASE_READER,
    Route,
    check_reply,
    materialize,
    reader_signature,
    requests,
)
from https_trial import db, dedicated_reader, require, restored
from target import TransferError

BATCH = 4096


def volume_floor(items):
    # Leave at least the same space free on this disk after writing the private copy.
    return 2 * sum((r[3] + 4095) // 4096 * 4096 + 4096 for r in items)


def verify_inventory(media, items):
    expected = {row[1]: row[3] for row in items}
    require(
        len(expected) == len(items) and media.resolve() == media and media.is_dir(), "Invalid inventory"
    )
    folders = {"wp"} | {"wp/" + key[:2] for key, _, _, _ in items if key.endswith("-wp")}
    total = count = 0
    for parent, dirs, files in os.walk(media):
        prefix = Path(parent).relative_to(media)
        for name in dirs:
            require(
                (prefix / name).as_posix() in folders and not (Path(parent) / name).is_symlink(),
                "Unexpected media directory",
            )
        for name in files:
            meta = (Path(parent) / name).lstat()
            require(
                stat.S_ISREG(meta.st_mode)
                and meta.st_nlink == 1
                and meta.st_mode & 0o777 == 0o444
                and expected.pop((prefix / name).as_posix(), None) == meta.st_size,
                "Unexpected file, size, permissions, link or alias",
            )
            total += meta.st_size
            count += 1
    require(not expected, "Incomplete simultaneous restore")
    return count, total


def assemble(root, items, saved, objects, packs):
    for folder in (root, objects, packs):
        archive.private(folder)
    require(
        not any(root.iterdir()) and shutil.disk_usage(root).free > volume_floor(items),
        "Insufficient free space or nonempty workspace",
    )
    for row in saved:
        key, name, sha, n = row
        require(list(db.read_rows(f"{key}|{sha}|{n}")) == [row], "Mismatched receipt name")
        if key.endswith("-wp"):
            archive.validate(row)
    missing = archive.remaining(items, saved)
    batches = list(archive.groups(missing))
    for group in batches:
        path = archive.pack_path(packs, group)
        require(path.is_file() and path.resolve() == path, "Missing private pack")
    for key, _, sha, n in saved:
        path = objects / key
        require(db.sha(path) == sha and path.stat().st_size == n, "Unexpected archived file")
    media, vault = root / "media", root / "vault"
    media.mkdir(mode=0o700)
    vault.mkdir(mode=0o755)
    vault.chmod(0o755)
    for key, name, sha, n in saved:
        materialize(objects / key, media / name, sha, n)
    for number, group in enumerate(batches, 1):
        # scan checks the source bytes, writes exclusively, and reads the staged
        # file back for a second hash. Never open the remote fetch path here.
        archive.scan(archive.pack_path(packs, group), group, media)
        for _, name, _, _ in group:
            item = media / name
            require(item.lstat().st_nlink == 1 and not item.is_symlink(), "Linked recovery file")
            item.chmod(0o444)
        if number % 50 == 0 or number == len(batches):
            print(number, "of", len(batches), "packs assembled", flush=True)
    for folder, _, _ in os.walk(media):
        Path(folder).chmod(0o755)
    return media, vault


def check_cache(route, h):
    # The four database-backed exceptions do not have a registered file,
    # including the non-empty SVGs. Only the verified archive can opt in.
    expected = "max-age=3600, must-revalidate" if route.key and route.size > 0 else "no-store"
    require(
        h.get("cloudflare-cdn-cache-control") == expected and not {"location", "set-cookie"} & set(h),
        "Unexpected origin cache rule",
    )


def responses(env, media, vault, routes, release_sha):
    replies = requests(env, media, vault, [{"path": r.path} for r in routes], release_sha)
    for route, out in zip(routes, replies, strict=True):
        check_reply(route, out)
        check_cache(route, out["headers"])


def exceptions(sql, assets):
    aliases = sql("""SELECT json_build_array(w.path,r.mime,r.object_key)
        FROM wp_recovered w JOIN wp_image_routes r ON r.path_hash=w.target_hash""")
    fixed = sql("""SELECT json_build_array(path,mime,sha256,octet_length(content))
        FROM wp_static_responses""")
    routes = []
    for path, mime, key in map(json.loads, aliases.splitlines()):
        sha, n = assets[key]
        routes.append(Route(path, mime, "alias", key, sha, n, True))
    for path, mime, sha, n in map(json.loads, fixed.splitlines()):
        routes.append(Route(path, mime, "static", "", sha, n, True))
    require(
        len(routes) == len({x.path for x in routes}) == 6
        and sum(x.action == "alias" for x in routes) == 2
        and sum(x.size == 0 for x in routes) == 1,
        "Check changes to static or restored URLs",
    )
    return routes


def replay(env, sql, media, vault, items, release_sha):
    # Deduplication can map an old URL to a matching editor upload. All
    # registered files have been verified, but only public routes are requested.
    assets = {key: (sha, n) for key, _, sha, n in items}
    require(len(assets) == len(items) > 0, "Duplicate or empty file inventory")
    required = {key for key in assets if key.endswith("-wp")}
    count = int(sql("SELECT count(*) FROM wp_image_routes"))
    require(count > 0 and required, "Empty archive")
    extra = exceptions(sql, assets)
    videos = sql("SELECT json_build_array(path,object_key) FROM video_files ORDER BY path")
    for path, key in map(json.loads, videos.splitlines()):
        require(key in required, "Unregistered video")
        sha, n = assets[key]
        extra.append(Route(path, "video/mp4", "video", key, sha, n, True))
    responses(env, media, vault, extra, release_sha)
    print("Recovered aliases, videos, static SVGs and empty PNG cache bypass OK", flush=True)
    start = monotonic()
    observed = {r.key for r in extra if r.key}
    checked = total = 0
    last = ""
    while checked < count:
        require(not last or re.fullmatch("[0-9a-f]{64}", last), "Invalid archive cursor")
        rows = sql(f"""SELECT json_build_array(path_hash,path,mime,object_key,action)
           FROM wp_image_routes WHERE path_hash > '{last}' ORDER BY path_hash LIMIT {BATCH}""")
        batch = []
        for cursor, path, mime, key, action in map(json.loads, rows.splitlines()):
            require(re.fullmatch("[a-f0-9]{64}", cursor) and last < cursor, "Unexpected archive order")
            require(key in assets, "Missing registered file for image URL")
            last = cursor
            sha, n = assets[key]
            batch.append(Route(path, mime, action, key, sha, n, False))
            observed.add(key)
            total += n
        require(batch and len(batch) <= BATCH, "Short URL inventory")
        responses(env, media, vault, batch, release_sha)
        checked += len(batch)
        if checked <= BATCH or checked % (BATCH * 5) == 0 or checked == count:
            print(
                "Reader checked",
                checked,
                "of",
                count,
                "image URLs at",
                round(monotonic() - start),
                "s",
                flush=True,
            )
    require(
        checked == count and required <= observed <= assets.keys(), "Unverified archive object or route"
    )
    print(
        checked + len(extra),
        "total URLs,",
        len(observed),
        "distinct uploaded objects,",
        total + sum(r.size for r in extra),
        "response bytes verified",
        flush=True,
    )


def trial(label):
    start = monotonic()
    release_sha = reader_signature(RELEASE_READER)
    print("Optimized offline reader", release_sha[:14], flush=True)
    dump, digest = db.verified_dump(label)
    _, saved = db.offline_input(dump, digest)
    with restored(label) as (env, sql, _):
        require(
            sql("SELECT count(*) FROM wp_offloaded") == "0", "External assets need a separate restore"
        )
        items = list(db.read_rows(sql("SELECT object_key,sha256,byte_count FROM media_objects")))
        require(items and len(items) > len(saved), "Expected a complete photo library")
        dedicated_reader(env, sql)
        with TemporaryDirectory(dir=db.DIR) as folder:
            media, vault = assemble(Path(folder), items, saved, db.OBJECTS, archive.PACKS)
            count, total = verify_inventory(media, items)
            print(
                count,
                "registered files available together,",
                total,
                "bytes at",
                round(monotonic() - start),
                "s",
                flush=True,
            )
            replay(env, sql, media, vault, items, release_sha)
            reader_signature(RELEASE_READER, release_sha)
        require(not Path(folder).exists(), "Unexpected leftover tree")
        db.verify_files(saved)
    print("Recovery mounts removed, private backup retained. Total", round(monotonic() - start), "s")


def main():
    if os.geteuid() == 0 or os.environ.get("ECON_TEST_RUN") or not __debug__:
        sys.exit("Run separately under a normal account")
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", required=True, metavar="DUMP")
    try:
        trial(cli.parse_args().offline)
    except TransferError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
