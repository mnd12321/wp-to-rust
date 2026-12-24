"""Simulate private backup constituents. Do not use the owner's files."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from candidate_trial import Route, reader_signature
from recovered_volume import (
    TransferError,
    archive,
    assemble,
    check_cache,
    replay,
    verify_inventory,
    volume_floor,
)


def row(data, suffix="wp"):
    sha = hashlib.sha256(data).hexdigest()
    key = sha + "-" + suffix
    name = f"wp/{sha[:2]}/{key}" if suffix == "wp" else key
    return key, name, sha, len(data)


class RestoredTree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.objects = self.root / "objects"
        self.packs = self.root / "packs"
        self.tree = self.root / "scratch"
        for directory in [self.objects, self.packs, self.tree]:
            directory.mkdir(mode=0o700)
        self.existing = [row(b"hero", "full"), row(b"image")]
        self.fresh = [row(b"separate"), row(b"packed")]
        for entry, contents in zip(self.existing, [b"hero", b"image"], strict=True):
            target = self.objects / entry[0]
            target.write_bytes(contents)
            target.chmod(0o600)
        self.inputs = {self.fresh[0]: b"separate", self.fresh[1]: b"packed"}
        self.pack = archive.pack_path(self.packs, sorted(self.fresh))
        self.pack.write_bytes(b"".join(self.inputs[x] for x in sorted(self.fresh)))
        self.pack.chmod(0o600)
        self.inventory = self.existing + self.fresh

    def restore(self):
        return assemble(self.tree, self.inventory, self.existing, self.objects, self.packs)

    def test_complete_inventory_with_packs_and_editor_files(self):
        data = self.pack.read_bytes()
        media, vault = self.restore()
        self.assertFalse(any(vault.iterdir()))
        self.assertEqual(verify_inventory(media, self.inventory), (4, 23))
        self.assertEqual(self.pack.read_bytes(), data)
        for key, name, sha, n in self.inventory:
            item = media / name
            self.assertEqual(item.stat().st_mode & 0o777, 0o444)
            self.assertEqual(hashlib.sha256(item.read_bytes()).hexdigest(), sha)
            self.assertEqual(item.stat().st_nlink, 1)
        self.assertGreater(volume_floor(self.inventory), sum(x[3] for x in self.inventory))
        with self.assertRaises(TransferError):
            self.restore()
        (media / "unexpected").write_bytes(b"?")
        with self.assertRaises(TransferError):
            verify_inventory(media, self.inventory)

    def test_refuse_alias_missing_file_or_overwrite(self):
        media, _ = self.restore()
        dest = media / self.inventory[0][1]
        dest.unlink()
        with self.assertRaises(TransferError):
            verify_inventory(media, self.inventory)
        dest.symlink_to(self.objects / self.inventory[0][0])
        with self.assertRaises(TransferError):
            verify_inventory(media, self.inventory)
        dest.unlink()
        os.link(self.objects / self.inventory[0][0], dest)
        with self.assertRaises(TransferError):
            verify_inventory(media, self.inventory)
        self.assertEqual((self.objects / self.inventory[0][0]).stat().st_mode & 0o777, 0o600)

    def test_no_part_of_missing_backup_can_be_fetched(self):
        self.pack.unlink()
        with self.assertRaises(TransferError):
            self.restore()
        self.assertFalse(any(self.packs.iterdir()))

    def test_malformed_receipt_does_not_escape(self):
        key, _, sha, n = self.existing[0]
        evil = (key, "../escape", sha, n)
        self.existing[0] = self.inventory[0] = evil
        with self.assertRaises(TransferError):
            self.restore()
        self.assertFalse((self.tree / "escape").exists())

    def test_legacy_paths_reuse_full_files_and_video_has_its_own_route(self):
        # The importer can map several old URLs to a matching editor asset.
        full, image, video, _ = self.inventory
        spare = row(b"spare", "thumb")
        ordered = [image, full, full]

        def query(statement):
            if "FROM wp_image_routes WHERE path_hash" in statement:
                return "\n".join(
                    json.dumps([f"{n + 1:064x}", f"/{n}.png", "image/png", r[0], "keep"])
                    for n, r in enumerate(ordered)
                )
            if "FROM wp_image_routes" in statement:
                return "3"
            if "FROM video_files" in statement:
                return json.dumps(["/clip.mp4", video[0]])
            raise AssertionError("Unrecognized query")

        seen = []

        def collect(env, media, vault, routes, digest):
            seen.extend((r.path, r.sha) for r in routes)

        items = [full, image, video, spare]
        with (
            patch("recovered_volume.exceptions", return_value=[]),
            patch("recovered_volume.responses", collect),
        ):
            replay(None, query, None, None, items, "fake")
            self.assertCountEqual(
                seen,
                [
                    ("/clip.mp4", video[2]),
                    ("/0.png", image[2]),
                    ("/1.png", full[2]),
                    ("/2.png", full[2]),
                ],
            )
            for broken in (items[1:], items + [row(b"orphan")], items + [image]):
                with self.assertRaises(TransferError):
                    replay(None, query, None, None, broken, "fake")

    def test_reader_must_match_the_first_batch(self):
        binary = self.root / "worker"
        data = b"one version"
        binary.write_bytes(data)
        binary.chmod(0o700)
        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(reader_signature(binary), digest)
        reader_signature(binary, digest)
        linked = self.root / "linked"
        linked.symlink_to(binary)
        with self.assertRaises(TransferError):
            reader_signature(linked, digest)
        binary.write_bytes(b"changed")
        with self.assertRaises(TransferError):
            reader_signature(binary, digest)
        binary.chmod(0o600)
        with self.assertRaises(TransferError):
            reader_signature(binary)

    def test_only_positive_registered_objects_and_aliases_receive_archive_ttl(self):
        for action, mime, size, cache in [
            ("static", "image/png", 0, False),
            ("static", "image/svg+xml", 64, False),
            ("keep", "image/png", 0, False),
            ("keep", "image/png", 64, True),
            ("alias", "image/png", 64, True),
        ]:
            key = "" if action == "static" else "0" * 64 + "-wp"
            path = "/wp-content/uploads/2024/02/a." + ("png" if mime == "image/png" else "svg")
            item = Route(path, mime, action, key, "0" * 64, size, False)
            headers = {
                "cloudflare-cdn-cache-control": "max-age=3600, must-revalidate" if cache else "no-store"
            }
            check_cache(item, headers)
            for changed in [{"cloudflare-cdn-cache-control": "public"}, {}, dict(headers, location="/")]:
                with self.assertRaises(TransferError):
                    check_cache(item, changed)
