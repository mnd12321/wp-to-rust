"""Only smaller, verified WebP siblings may be advertised. Disposable DB and local bytes."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

from http_check import check, png, req, upload

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from ingest import Record, commit, load_media, stage
from pictures import candidates, inspect, register
from target import Target, TransferError


def run():
    target = Target("disposable")
    records = []
    data = {}
    assets = []
    original = png(174)
    uploaded = upload(original, name="paired.png")
    webp = check("GET", uploaded["thumb"])
    assert webp[:4] == b"RIFF" and len(webp) < len(original) + 192

    def record(path, body, owner, kind, width=2, mime="image/png", action="keep"):
        digest = hashlib.sha256(body).hexdigest()
        data[digest] = body
        entry = Record.create(path, digest, len(body), mime, [[owner, kind, width, 1]], action)
        records.append(entry)
        return entry

    for i in range(78001, 78009):
        path = f"2025/01/Paired-{i}.png"
        # Extra trailing bytes on the original make the size comparison independent of encoder version.
        src = record(path, original + b"\0" * 192, i, "full")
        assets.append(
            dict(
                id=i,
                path=src.path,
                thumb=src.path,
                width=2,
                height=1,
                alt="사진",
                caption="",
                credit="",
                description="",
                created="2025-01-15T00:00:00Z",
            )
        )
        body = webp
        if i == 78002:
            body += b"\0" * 400
        if i == 78003:
            body = webp[:12]
        if i == 78008:
            body = check("GET", upload(png(9), name="different.png")["thumb"])
        sibling = path + (".webp" if i != 78006 else ".unrelated.webp")
        record(
            sibling,
            body,
            i if i != 78005 else 78001,
            "webp:full",
            3 if i == 78004 else 2,
            "image/webp",
            "keep" if i != 78007 else "hold",
        )
    stage(target, records, lambda r: data[r.digest])
    assert commit(target, records) == len(records)
    assert load_media(target, assets) == len(assets)
    objects = {r.key: (r.digest, r.size) for r in records}
    first, side = records[:2]
    available = candidates(target)
    assert (first.key, side.key) in available
    shapes = inspect(target, objects, [(a.key, b.key) for a, b in zip(records[::2], records[1::2])])
    assert shapes == {(first.key, side.key): ("image/png", 2, 1)}
    try:
        inspect(target, {**objects, side.key: ("0" * 64, side.size)}, [(first.key, side.key)])
    except TransferError:
        pass
    else:
        raise AssertionError("Mismatched digest was accepted")
    doc = dict(
        title="사진 선택 검사",
        category="car",
        author="검수팀",
        slug="paired-images",
        featured=78001,
        blocks=[dict(kind="image", asset=a["id"], alt="이전 주소") for a in assets],
    )
    post = check("POST", "/api/articles", req(doc, "publish"))
    path = post["livePath"]
    assert "<picture>" not in check("GET", path).decode()
    scope = {first.fingerprint, side.fingerprint}
    unrelated = {r.fingerprint for r in records[2:4]}
    for invalid in (set(), {"invalid"}, {first.fingerprint, "'" + "0" * 63}):
        try:
            candidates(target, scope=invalid)
        except TransferError:
            pass
        else:
            raise AssertionError("Invalid or unbounded alternative scope")
    assert candidates(target, scope=scope) == [(first.key, side.key)]
    assert candidates(target, scope=unrelated) == []
    assert register(target, objects, {}, scope=unrelated) == (0, 0)
    assert register(target, objects, shapes, scope=unrelated) == (0, 0)
    assert "<picture>" not in check("GET", path).decode()
    assert register(target, objects, shapes, scope=scope) == (1, 1)
    epoch = target.sql("SELECT epoch FROM reader_freshness")
    assert register(target, objects, shapes, scope=scope) == (1, 0)
    assert register(target, objects, shapes, scope=unrelated) == (0, 0)
    assert register(target, objects, shapes) == (1, 0)
    assert target.sql("SELECT epoch FROM reader_freshness") == epoch
    html = check("GET", path).decode()
    assert (
        '<picture><source type="image/webp" srcset="'
        + side.path
        + '"'
        + '><img src="'
        + first.path
        + '"'
        in html
    )
    assert all(x.path not in html for x in records[3::2])
    assert side.path in check("GET", "/").decode()
    for address in (path + "?amp=1", "/feed/"):
        other = check("GET", address).decode()
        assert first.path in other and side.path not in other
    assert check("GET", first.path) == data[first.digest] and check("GET", side.path) == webp
    if os.environ.get("ECON_TEST_BROWSER") == "1":
        subprocess.run(["node", "tests/browser/pictures.mjs"], check=True, cwd=BASE, timeout=80)
    # An incomplete second pass cannot silently replace approved pairs.
    try:
        register(target, objects, {(first.key, side.key): ("image/png", 3, 1)})
    except TransferError:
        pass
    else:
        raise AssertionError("Partial re-registration was accepted")
    try:
        register(target, objects, {}, scope=scope)
    except TransferError:
        pass
    else:
        raise AssertionError("Empty selections must protect existing alternatives")
    for broken in ({first.fingerprint}, scope):
        try:
            register(
                target,
                objects,
                shapes if broken != scope else {(first.key, side.key): ("image/png", 3, 1)},
                scope=broken,
            )
        except TransferError:
            pass
        else:
            raise AssertionError("Lost a registered alternative in scope")
    assert target.sql("SELECT count(*) FROM picture_sources") == "1"
    check("POST", "/api/articles", req(doc, "unpublish", post))
    print(
        "Verified smaller WebP only, fixed owner and shape, original HTML fallback, RSS/AMP and rollback OK"
    )


if __name__ == "__main__":
    run()
