"""Disposable read-only volume rehearsal. No credentials or online operations."""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from http_check import png, check, req
from media_http import get, media_response

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/transfer"))
from approval import Approval
from target import Target, TransferError
from ingest import Record, stage, commit, load_media


def refused(fn):
    try:
        fn()
    except TransferError:
        return
    raise AssertionError("Expected transfer to be held")


def main():
    target = Target("disposable")
    # This directory is exposed as a read-only test mount inside this disposable stack.
    folder = ROOT / ".local/dev/test-vault" / os.environ["ECON_TEST_RUN"]
    assert folder.is_dir() and not folder.is_symlink()
    folder.chmod(0o755)
    data = png(56)
    digest = hashlib.sha256(data).hexdigest()
    entry = Record.create(
        "2024/07/photo-before-scale.png",
        digest,
        len(data),
        "image/png",
        [[8814, "full", 2, 1]],
        "review",
    )
    hot = Record.create("2025/11/active-copy.png", digest, len(data), "image/png", [], "keep")
    archive = folder / "sha256" / digest[:2] / digest
    assert not archive.exists()

    def source(_):
        return data

    stamp = "a" * 64
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        log = root / "archive-approval.json"
        backup = root / (digest + "-wp")
        log.write_text(
            json.dumps(dict(catalog=stamp, digests=[digest], verified_independent_backup=True))
        )
        refused(lambda: Approval.read(log, "b" * 64, root))
        permit = Approval.read(log, stamp, root)
        refused(lambda: stage(target, [hot], source, archive=permit))
        refused(lambda: stage(target, [entry], source, archive=permit))
        backup.write_bytes(b"!" * len(data))
        refused(lambda: stage(target, [entry], source, archive=permit))
        backup.write_bytes(data)
        refused(lambda: stage(target, [entry], source, archive=permit))
        get(entry.path, 404)
        archive.parent.mkdir(parents=True, exist_ok=True)
        for part in (folder / "sha256", archive.parent):
            part.chmod(0o755)
        archive.write_bytes(data)
        archive.chmod(0o644)
        try:
            assert stage(target, [entry], source, archive=permit) == 0
            assert commit(target, [entry]) == 1
            assert target.sql("SELECT count(*) FROM wp_offloaded") == "1"
            assert stage(target, [entry], source, archive=permit) == 0 and commit(target, [entry]) == 0
            backup.write_bytes(b"!" * len(data))
            refused(lambda: stage(target, [entry], source, archive=permit))
            backup.write_bytes(data)
            assert get(entry.path)[0] == data
            media_response(entry.path)
            assert (
                load_media(
                    target,
                    [
                        dict(
                            id=8814,
                            path=entry.path,
                            thumb=entry.path,
                            width=2,
                            height=1,
                            created="2024-07-01T00:00:00Z",
                            alt="읽기 전용",
                        )
                    ],
                )
                == 1
            )
            doc = dict(
                title="복원 검수",
                category="car",
                slug="cold-rehearsal",
                author="검수",
                blocks=[dict(kind="image", asset=8814)],
            )
            saved = check("POST", "/api/articles", req(doc))
            archive.write_bytes(b"x" * len(data))
            _, h = get(entry.path, 503)
            assert h.get("retry-after") == "30"
            check("POST", "/api/articles", req(doc, "publish", saved), 503)
            assert check("GET", "/api/articles/" + str(saved["id"]))["version"] == 1
            archive.unlink()
            get(entry.path, 503)
            archive.write_bytes(backup.read_bytes())
            archive.chmod(0o644)
            assert get(entry.path)[0] == data
            approved = check("POST", "/api/articles", req(doc, "publish", saved))
            assert approved["status"] == "published"
        finally:
            archive.unlink(missing_ok=True)
            archive.parent.rmdir()
            (folder / "sha256").rmdir()
    print(
        "Cold archive approval, dual-copy check, media hold, corrupt/missing 503, recovery and publish OK"
    )


if __name__ == "__main__":
    main()
