"""Rehearse all article transactions without mirroring the image library on this Mac.

Only a fresh test project with the real pilot may be used. A dummy reference can
exercise relational checks but cannot serve any new bytes or prove image integrity.
"""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import monotonic

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from http_check import check, req
from ingest import TYPES, apply, load_media
from press import groups, history, protected, required_media, stream_payload
from publication import (
    ARCHIVE,
    SAMPLE,
    combined_directory,
    combined_maps,
    media_rows,
    require,
)
from target import Target, checked_catalog


def placeholders(t, expected):
    real = set(t.sql("SELECT path_hash FROM wp_image_routes").splitlines())
    require(len(real) == 44, "Expected the real 44-path pilot")
    with closing(
        sqlite3.connect((ARCHIVE / "image-plan.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS src", (checked_catalog()[0].as_uri() + "?mode=ro&immutable=1",))
        sql = """SELECT p.id,p.wire,f.ext,f.owners FROM paths p JOIN src.files f USING(id)
               WHERE p.rank<=3 AND f.proposal='keep'"""
        remaining = expected - real
        for ident, url, ext, owners in db.execute(sql).fetchall():
            name = ident.hex()
            if name in real:
                continue
            remaining.discard(name)
            digest = sha256(b"missing-test-object/" + ident).hexdigest()
            yield dict(
                fingerprint=name,
                path=url,
                key=digest + "-wp",
                digest=digest,
                size=1,
                mime=TYPES[ext],
                action="keep",
                receipt=None,
                owners=json.loads(owners),
            )
        require(not remaining, "Missing article address")


def run():
    require(
        __debug__
        and os.environ.get("ECON_LOOP_PORT") == "4281"
        and not os.environ.get("ECON_RELEASE_MODE"),
        "Test stack only",
    )
    t = Target("disposable")
    port = subprocess.check_output(["site/ops/compose.sh", "port", "gateway", "4280"], text=True).strip()
    require(port == "127.0.0.1:4281", "Wrong loopback project")
    require(
        t.sql("""SELECT (SELECT count(*) FROM wp_imports),(SELECT count(*) FROM versions),
        (SELECT count(*) FROM media),(SELECT count(*) FROM events),(SELECT count(*) FROM wp_reconciliation)""")
        == "10|10|27|0|0",
        "Pilot project only",
    )
    start = monotonic()
    pilot = {p["id"]: p for p in json.loads(SAMPLE.read_bytes())["articles"]}
    mapping = {p["id"]: p for p in combined_maps()}
    directory = combined_directory()
    assets = media_rows()
    required = required_media(assets, mapping, pilot, directory)
    print(len(required), "required paths validated", round(monotonic() - start), "s")
    path = "/api/articles/" + str(next(iter(pilot)))
    prior = check("GET", path)
    revised = check(
        "POST", "/api/articles", req(dict(prior["doc"], title="임시 편집 이력 보존 시험"), "save", prior)
    )
    assert revised["version"] == 2 and revised["liveVersion"] == 1
    added = 0
    for batch in groups(placeholders(t, required), 4000):
        assert apply(t, "routes.sql", batch) == len(batch)
        added += len(batch)
    print(added, "metadata placeholders", round(monotonic() - start), "s")
    for turn in [1, 2]:
        frozen = history(t)
        changed = apply(t, "directory.sql", directory)
        print("Pass", turn, "directory changes", changed)
        photos = 0
        for batch in groups(assets.values(), 800):
            photos += load_media(t, batch)
        print("New photo records", photos, round(monotonic() - start), "s")
        count = created = 0
        for group in groups(stream_payload(mapping, pilot), 200):
            created += apply(t, "articles.sql", group)
            count += len(group)
            if count % 2000 == 0:
                print("Processed", count, round(monotonic() - start), "s")
        protected(t, frozen)
        assert check("GET", path) == revised
        assert t.sql("SELECT count(*) FROM wp_reconciliation") == str(len(mapping))
        assert t.sql("SELECT article_id,rev,action FROM events") == f"{revised['id']}|2|save"
        assert count == len(mapping)
        assert created == (len(mapping) - len(pilot) if turn == 1 else 0)
        if turn == 2:
            assert changed == photos == 0
        print(
            "Added",
            created,
            "preserved",
            len(frozen),
            "history entries",
            round(monotonic() - start),
            "s",
        )
    print("Two imports, pilot edit and zero dispatch OK. No verification of new image bytes here.")


if __name__ == "__main__":
    run()
