"""Run against an in-process object store. Never resolves real account settings."""

import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
from unittest import TestCase, main
from botocore.exceptions import ClientError, ReadTimeoutError
from mirror import mirror_one, sync, restore, read_manifest, MirrorError

BODY = b"private synthetic image"
SHA = hashlib.sha256(BODY).hexdigest()
KEY = "sha256/" + SHA[:2] + "/" + SHA


def error(status):
    return ClientError(
        {
            "Error": {"Code": str(status), "Message": "not for logs"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "PutObject",
    )


class MemoryR2:
    def __init__(self):
        self.data = {}
        self.calls = []
        self.failure = None
        self.lost = False

    def put_object(self, Bucket, Key, Body, IfNoneMatch, **kw):
        assert Bucket == "local-test" and IfNoneMatch == "*"
        self.calls.append("PUT")
        if self.failure:
            raise error(self.failure)
        if Key in self.data:
            raise error(412)
        self.data[Key] = Body
        if self.lost:
            raise ReadTimeoutError(endpoint_url="private-host")

    def get_object(self, Bucket, Key, **kw):
        self.calls.append("GET")
        if Key not in self.data:
            raise error(404)
        return {"Body": BytesIO(self.data[Key]), "ContentLength": len(self.data[Key])}


class Mirror(TestCase):
    def setUp(self):
        self.r2 = MemoryR2()

    def send(self):
        return mirror_one(self.r2, "local-test", SHA, BODY)

    def test_normal_and_repeat(self):
        self.send()
        self.send()
        self.assertEqual(self.r2.data, {KEY: BODY})
        self.assertEqual(self.r2.calls, ["PUT", "GET", "PUT", "GET"])

    def test_response_lost_after_success(self):
        self.r2.lost = True
        self.send()
        self.assertEqual(self.r2.calls, ["PUT", "GET"])

    def test_refuse_wrong_checksum_before_io(self):
        with self.assertRaises(MirrorError):
            mirror_one(self.r2, "local-test", "0" * 64, BODY)
        self.assertFalse(self.r2.calls)

    def test_never_override_corruption(self):
        self.r2.data[KEY] = b"Z" * len(BODY)
        with self.assertRaises(MirrorError):
            self.send()
        self.assertEqual(self.r2.data[KEY], b"Z" * len(BODY))

    def test_forbidden_and_bad_request_stop(self):
        for code in [400, 403, 429, 500]:
            self.r2 = MemoryR2()
            self.r2.failure = code
            with self.assertRaises(MirrorError) as e:
                self.send()
            self.assertNotIn("not for logs", str(e.exception))
            self.assertEqual(self.r2.calls, ["PUT"])

    def test_cycle_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            a = SHA + "-full"
            b = "0" * 64 + "-thumb"
            for name in [a, b]:
                (path / name).write_bytes(BODY)
            manifest = path / "list.tsv"
            manifest.write_text("".join(f"{key}\t{SHA}\t{len(BODY)}\n" for key in [a, b]))
            rows = read_manifest(manifest)
            self.assertEqual(sync(rows, path, None, None)["objects"], 1)
            self.assertFalse(self.r2.calls)
            self.assertEqual(sync(rows, path, self.r2, "local-test")["objects"], 1)
            self.assertEqual(self.r2.calls, ["PUT", "GET"])
            dest = path / "new"
            restore(rows, dest, self.r2, "local-test")
            self.assertEqual((dest / a).read_bytes(), BODY)
            self.assertEqual((dest / b).read_bytes(), BODY)
            with self.assertRaises(MirrorError):
                restore(rows, dest, self.r2, "local-test")
            (path / a).write_bytes(b"Z" * len(BODY))
            with self.assertRaises(MirrorError):
                sync(rows, path, self.r2, "local-test")

    def test_wordpress_shard_and_flat_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve()
            name = SHA + "-wp"
            shard = path / "wp" / SHA[:2]
            shard.mkdir(parents=True)
            (shard / name).write_bytes(BODY)
            manifest = path / "list.tsv"
            manifest.write_text(f"{name}\t{SHA}\t{len(BODY)}\n")
            rows = read_manifest(manifest)
            self.assertEqual(sync(rows, path, self.r2, "local-test")["objects"], 1)
            dest = path / "restored"
            restore(rows, dest, self.r2, "local-test")
            self.assertEqual((dest / name).read_bytes(), BODY)
            self.assertEqual(sync(rows, dest)["objects"], 1)
            manifest.write_text(f"{name}\t{SHA}\t41000000\n")
            self.assertIn(name, read_manifest(manifest))
            manifest.write_text(f"{name}\t{'0' * 64}\t{len(BODY)}\n")
            with self.assertRaises(MirrorError):
                read_manifest(manifest)
            (path / name).symlink_to(shard / name)
            with self.assertRaises(MirrorError):
                sync(rows, path)

    def test_reject_ambiguous_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "list"
            row = SHA + "-full\t" + SHA + "\t2\n"
            for value in [
                "",
                "../" + row,
                row + row,
                row.replace("\t2", "\t-1"),
                row.replace("\t2", "\t30000000"),
            ]:
                path.write_text(value)
                with self.assertRaises(MirrorError):
                    read_manifest(path)


if __name__ == "__main__":
    main()
