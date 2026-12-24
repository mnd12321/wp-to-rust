"""Validate cold and local selection without any backup or network."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from candidate_trial import (
    Route,
    TransferError,
    check_reply,
    classify,
    materialize,
    reference,
)


def case(path="a.png", action="review", active=False, content=b"abcd"):
    sha = hashlib.sha256(content).hexdigest()
    return Route(
        "/wp-content/uploads/2024/01/" + path,
        "image/png",
        action,
        sha + "-wp",
        sha,
        len(content),
        active,
    )


class Vault(unittest.TestCase):
    def test_shared_object_never_moved_if_one_alias_is_hot(self):
        cold, keep = case(), case("b.png", "keep")
        other = case("c.png", "original", False, b"same")
        required = {x.key: (x.sha, x.size) for x in [cold, keep, other]}
        for hot in [keep, case("b.png", "hold"), case("b.png", "original", True)]:
            self.assertEqual(classify([cold, hot, other], required), {other.key})
        self.assertEqual(classify([cold, other], required), set(required))
        with self.assertRaises(TransferError):
            classify([cold, cold, other], required)
        with self.assertRaises(TransferError):
            classify([cold], required)
        with self.assertRaises(TransferError):
            classify([case("../a.png")], {cold.key: (cold.sha, 4)})
        with self.assertRaises(TransferError):
            classify([cold], {cold.key: (cold.sha, 3)})

    def test_stage_only_new_private_copies(self):
        r = case()
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            src = root / "backup"
            src.write_bytes(b"abcd")
            target = root / "scratch" / r.sha
            with self.assertRaises(TransferError):
                materialize(src, target, r.sha, 5)
            materialize(src, target, r.sha, r.size)
            self.assertFalse(src.samefile(target))
            self.assertEqual(target.read_bytes(), src.read_bytes())
            with self.assertRaises(TransferError):
                materialize(src, target, r.sha, r.size)
            link = root / "alias"
            link.symlink_to(src)
            with self.assertRaises(TransferError):
                materialize(link, root / "test", r.sha, r.size)

    def test_shared_and_sitemap_references_match_by_lookup_name(self):
        base = "/wp-content/uploads/2024/01/"
        expected = reference(base + "한글.jpg")
        self.assertIsNotNone(expected)
        self.assertEqual(
            expected, reference("https://econmingle.com" + base + "%ED%95%9C%EA%B8%80.jpg?w=800")
        )
        self.assertEqual(expected, reference(base + "한글.jpg#part"))
        self.assertNotEqual(expected, reference(base + "한글.JPG"))
        self.assertIsNone(reference("https://example.org" + base + "한글.jpg"))
        with self.assertRaises(TransferError):
            reference(base + "%2F.jpg")

    def test_reader_mounts_only_both_private_subdirectories(self):
        from candidate_trial import require_trees

        with TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            parent = base / "tmp00000000"
            parent.mkdir(mode=0o700)
            media, vault = parent / "media", parent / "vault"
            media.mkdir()
            vault.mkdir()
            require_trees(media, vault, base)
            for a, b in [(parent, vault), (media, media), (media, base), (vault, media)]:
                with self.assertRaises(TransferError):
                    require_trees(a, b, base)
            parent.chmod(0o755)
            with self.assertRaises(TransferError):
                require_trees(media, vault, base)
            parent.chmod(0o700)
            vault.rmdir()
            vault.symlink_to(media)
            with self.assertRaises(TransferError):
                require_trees(media, vault, base)

    def test_header_and_bytes(self):
        r = case()
        response = dict(
            status=200,
            sha256=r.sha,
            size=4,
            text="",
            headers={
                "content-length": "4",
                "content-type": r.mime,
                "etag": '"' + r.sha + '"',
                "x-content-type-options": "nosniff",
            },
        )
        check_reply(r, response)
        for altered in [
            dict(status=404),
            dict(size=3),
            dict(sha256="0" * 64),
            dict(text="raw"),
            dict(headers={**response["headers"], "set-cookie": "unsafe"}),
        ]:
            with self.assertRaises(TransferError):
                check_reply(r, {**response, **altered})
