"""Replay proposed archive placements against a sealed backup, never a running site."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / d) for d in ("tests/archive", "infra/vultr", "tools/transfer")]
from catalog import CatalogError, encode_route
from https_trial import (
    container,
    db,
    dedicated_reader,
    mount,
    require,
    restored,
    run,
    volume,
)
from ingest import TYPES, wire_name
from readership import token
from storage_audit import candidate_files
from target import TransferError

KEY = re.compile("[a-f0-9]{64}-wp")
EMPTY = hashlib.sha256(b"").hexdigest()


@dataclass(frozen=True)
class Route:
    path: str
    mime: str
    action: str
    key: str
    sha: str
    size: int
    active: bool


def classify(routes, required):
    """One active or protected alias vetoes the entire proposed object."""
    seen = set()
    paths = set()
    hot = set()
    for route in routes:
        try:
            name = wire_name(route.path)
            canonical = encode_route(name)[1]
        except (CatalogError, ValueError) as error:
            raise TransferError("Malformed image name") from error
        require(
            route.path == canonical
            and route.path not in paths
            and route.mime == TYPES.get(name.rsplit(".", 1)[-1].lower())
            and route.action in {"keep", "hold", "original", "review"}
            and KEY.fullmatch(route.key)
            and route.key == route.sha + "-wp"
            and type(route.size) is int
            and 0 < route.size <= 64 * 1024 * 1024
            and type(route.active) is bool
            and required.get(route.key) == (route.sha, route.size),
            "Inconsistent or repeated candidate",
        )
        paths.add(route.path)
        seen.add(route.key)
        if route.active or route.action in {"keep", "hold"}:
            hot.add(route.key)
    require(seen and seen == required.keys(), "Incomplete object coverage")
    return seen - hot


def materialize(source, dest, sha, size):
    """Private, exclusive copies only. No shared inodes with recovery files."""
    require(
        source == source.resolve()
        and source.is_file()
        and source.stat().st_size == size
        and dest == dest.resolve()
        and not dest.exists()
        and not dest.is_symlink(),
        "Unsafe source or scratch file",
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, dest.open("xb") as out:
        shutil.copyfileobj(src, out, 1024 * 1024)
    with dest.open("rb") as f:
        require(
            not dest.samefile(source)
            and dest.stat().st_size == size
            and hashlib.file_digest(f, "sha256").hexdigest() == sha,
            "Incorrect file copy",
        )
    dest.chmod(0o444)


def check_reply(route, response):
    h = response.get("headers", {})
    require(
        response.get("status") == 200
        and response.get("text") == ""
        and response.get("size") == route.size
        and response.get("sha256") == route.sha
        and h.get("content-type") == route.mime
        and h.get("content-length") == str(route.size)
        and h.get("etag") == f'"{route.sha}"'
        and h.get("x-content-type-options") == "nosniff"
        and not {"location", "set-cookie"} & set(h),
        "Unexpected image, redirect or cookie",
    )


def keys_sql(keys):
    require(keys and all(KEY.fullmatch(k) for k in keys), "Bad storage key")
    return ",".join("('" + k + "')" for k in sorted(keys))


def reference(value):
    """Compare as the route resolver does, including Unicode and percent encodings."""
    parsed = urlsplit(value)
    if parsed.netloc and parsed.hostname not in {"econmingle.com", "www.econmingle.com"}:
        return None
    if not parsed.path.startswith("/wp-content/uploads/"):
        return None
    key = token(parsed.path)
    require(key, "Ambiguous reference to an uploaded image")
    return key


def inventory(sql, required):
    # Include every alias (even outside the initial proposal). Avoid moving the current
    # article image, thumbnail, alternate rendition, restored PNG or sitemap target.
    refs = sql("""
        SELECT to_json(path) FROM (
          SELECT unnest(images) AS path FROM wp_sitemap_images
          UNION SELECT picture_path FROM wp_search_reference
          UNION SELECT image FROM info_pages
          UNION SELECT m.path FROM live_assets l JOIN media m ON m.id=l.media_id
          UNION SELECT m.thumb FROM live_assets l JOIN media m ON m.id=l.media_id
          UNION SELECT projection->>'variant' FROM wp_blocks WHERE projection->>'kind'='image'
          UNION SELECT part->>'src' FROM wp_figure_blocks CROSS JOIN LATERAL jsonb_array_elements(parts) part
        ) q WHERE path IS NOT NULL""")
    active = {reference(json.loads(line)) for line in refs.splitlines()}
    active.discard(None)
    require(active, "Missing image references")
    raw = sql(f"""
        WITH proposed(object_key) AS (VALUES {keys_sql(required)}),
        protect(path_hash) AS (
          SELECT original_hash FROM picture_sources UNION SELECT choice_hash FROM picture_sources
          UNION SELECT picture_hash FROM wp_search_reference WHERE picture_hash IS NOT NULL
          UNION SELECT target_hash FROM wp_recovered)
        SELECT json_build_array(r.path,r.mime,r.action,r.object_key,m.sha256,m.byte_count,
                                p.path_hash IS NOT NULL)
        FROM wp_image_routes r JOIN proposed USING(object_key) JOIN media_objects m USING(object_key)
        LEFT JOIN protect p USING(path_hash) ORDER BY r.path_hash""")
    routes = []
    for line in raw.splitlines():
        path, mime, action, key, sha, n, protected = json.loads(line)
        routes.append(Route(path, mime, action, key, sha, n, protected or reference(path) in active))
    return routes


def simulate(env, sql, cold):
    # A private fixture visible to the projection owner only. No offload receipt,
    # permission or external object is created on behalf of the real application.
    require(
        env.get("ECON_INTEGRATION_TEST") == "disposable"
        and re.fullmatch("[0-9]{11}", env["ECON_TEST_RUN"])
        and sql(
            """SELECT current_database(),current_setting('listen_addresses')='',
              (SELECT count(*) FROM staff_accounts),(SELECT count(*) FROM public.wp_offloaded),
              (SELECT count(*) FROM inquiries)"""
        )
        == "econdev|t|0|0|0",
        "Requires an empty, detached rehearsal",
    )
    sql(f"""BEGIN;
       CREATE TABLE public.simulated_keys(object_key text PRIMARY KEY);
       INSERT INTO public.simulated_keys VALUES {keys_sql(cold)};
       GRANT SELECT ON public.simulated_keys TO econ_projection;
       ANALYZE public.simulated_keys;
       CREATE OR REPLACE VIEW reader.wp_offloaded AS
         SELECT object_key FROM public.wp_offloaded UNION ALL SELECT object_key FROM public.simulated_keys;
       COMMIT;""")
    require(sql("SELECT count(*) FROM reader.wp_offloaded") == str(len(cold)), "Incomplete fixture")


def staging(root, required, cold):
    media, vault = root / "media", root / "vault"
    require(
        root.resolve() == root
        and root.stat().st_mode & 0o077 == 0
        and shutil.disk_usage(root).free >= 3 * sum(n for _, n in required.values()),
        "Private scratch space required",
    )
    copies = {}
    for key, (sha, n) in required.items():
        local = media / "wp" / sha[:2] / key
        other = vault / "sha256" / sha[:2] / sha
        here, missing = (other, local) if key in cold else (local, other)
        materialize(db.OBJECTS / key, here, sha, n)
        require(not missing.exists(), "Duplicate staging copy")
        copies[key] = here
    # Containers see only each readonly leaf. The enclosing temporary directory stays 0700.
    for tree in (media, vault):
        require(tree.is_dir(), "Need both media and simulated archive files")
        for folder, _, _ in os.walk(tree):
            Path(folder).chmod(0o755)
    return media, vault, copies


def require_trees(media, vault, base):
    parent = media.parent
    require(
        parent.parent == base
        and parent.name.startswith("tmp")
        and media.name == "media"
        and vault == parent / "vault"
        and parent.stat().st_mode & 0o077 == 0
        and all(p.is_dir() and p == p.resolve() and ":" not in str(p) for p in (media, vault)),
        "Only private scratch mounts are allowed",
    )


RELEASE_READER = BASE / ".local/dev/build/release/public_reader"


def reader_signature(path, expected=None):
    require(
        path.is_file() and not path.is_symlink() and os.access(path, os.X_OK),
        "Build the isolated reader first",
    )
    with path.open("rb") as f:
        value = hashlib.file_digest(f, "sha256").hexdigest()
    require(
        value != EMPTY and (expected is None or expected == value),
        "Reader changed during the full replay",
    )
    return value


def requests(env, media, vault, inputs, release_sha=None):
    require(env.get("ECON_INTEGRATION_TEST") == "disposable", "Use a local proof project")
    require_trees(media, vault, db.DIR)
    program = BASE / ".local/dev/build/debug/public_reader"
    if release_sha is not None:
        reader_signature(RELEASE_READER, release_sha)
        program = RELEASE_READER
    socket = "econmingle-check-" + env["ECON_TEST_RUN"] + "_db_sock"
    args = [
        "docker",
        "run",
        "--rm",
        "-i",
        *container("none", "33:33"),
        *volume(socket, "/var/run/postgresql"),
        *mount(program, "/reader"),
        "-v",
        f"{media}:/media:ro",
        "-v",
        f"{vault}:/vault:ro",
        "--entrypoint",
        "/reader",
        "postgres:17-bookworm",
        "--isolated-proof",
    ]
    data = b"".join(json.dumps(i, separators=(",", ":")).encode() + b"\n" for i in inputs)
    replies = run(args, env, data=data, timeout=720).splitlines()
    require(len(replies) == len(inputs), "Incomplete attempt")
    return [json.loads(raw) for raw in replies]


def limited(fetch, r, copy):
    head, fresh, part = fetch(
        [
            {"path": r.path, "head": True},
            {"path": r.path, "validator": f'"{r.sha}"'},
            {"path": r.path, "first_bytes": True},
        ]
    )
    for item, status in ((head, 200), (fresh, 304)):
        require(
            item["status"] == status
            and item["size"] == 0
            and item["sha256"] == EMPTY
            and item["headers"].get("etag") == f'"{r.sha}"',
            "Incorrect HEAD or validator",
        )
    require(head["headers"].get("content-length") == str(r.size), "Missing image length")
    with copy.open("rb") as f:
        sha = hashlib.sha256(f.read(4)).hexdigest()
    require(
        part["status"] == 206
        and part["size"] == 4
        and part["sha256"] == sha
        and part["headers"].get("content-range") == f"bytes 0-3/{r.size}",
        "Incorrect image range",
    )


def faults(fetch, r, copy, vault):
    # Only move our private scratch file. Keep its good version outside both mounts.
    require(
        copy.is_relative_to(vault) and copy.resolve() == copy and copy.stat().st_nlink == 1,
        "Expected a disposable copy",
    )
    parked = vault.parent / "parked"
    require(not parked.exists(), "Fault staging already present")
    copy.rename(parked)
    try:
        missing = fetch([{"path": r.path}])[0]
        with copy.open("xb") as f:
            f.truncate(r.size)
        copy.chmod(0o444)
        corrupt = fetch([{"path": r.path}])[0]
        for response in (missing, corrupt):
            require(
                response["status"] == 503
                and response["sha256"] != r.sha
                and "no-store" in response["headers"].get("cache-control", "")
                and "location" not in response["headers"],
                "Bad file did not fail closed",
            )
    finally:
        parked.replace(copy)
    check_reply(r, fetch([{"path": r.path}])[0])


def trial(label):
    dump, digest = db.verified_dump(label)
    _, saved = db.offline_input(dump, digest)
    with restored(label) as (env, sql, _):
        required = candidate_files(sql)
        source = [row for row in saved if row[0] in required]
        require({k: (sha, n) for k, _, sha, n in source} == required, "Missing private candidates")
        db.verify_files(source)
        routes = inventory(sql, required)
        cold = classify(routes, required)
        print(
            len(routes),
            "routes,",
            sum(r.active for r in routes),
            "active,",
            len(cold),
            "eligible files,",
            sum(required[k][1] for k in cold),
            "bytes,",
            len(required) - len(cold),
            "protected files",
            flush=True,
        )
        dedicated_reader(env, sql)
        simulate(env, sql, cold)
        with TemporaryDirectory(dir=db.DIR) as folder:
            media, vault, copies = staging(Path(folder), required, cold)

            def fetch(inputs):
                return requests(env, media, vault, inputs)

            responses = fetch([{"path": r.path} for r in routes])
            for r, response in zip(routes, responses, strict=True):
                check_reply(r, response)
            print(
                len(routes),
                "original URLs verified,",
                sum(r.key in cold for r in routes),
                "served only from temporary archive",
                flush=True,
            )
            for is_cold in [False, True]:
                example = next(r for r in routes if (r.key in cold) == is_cold and r.size >= 4)
                limited(fetch, example, copies[example.key])
                if is_cold:
                    faults(fetch, example, copies[example.key], vault)
        db.verify_files(source)
        require(sql("SELECT count(*) FROM public.wp_offloaded") == "0", "Real receipt table changed")
        print(
            "Local and archive HEAD/304/range OK, missing and damaged file 503, repair 200. Backup intact."
        )


def main():
    if os.geteuid() == 0 or not __debug__ or os.environ.get("ECON_TEST_RUN"):
        sys.exit("Run as a normal user")
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", required=True)
    try:
        trial(cli.parse_args().offline)
    except TransferError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
