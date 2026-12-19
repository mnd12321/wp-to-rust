import hashlib
import tempfile
import unittest
from pathlib import Path
from catalog import CatalogError, encode_route, classify, summary, create, insert, finalize, lookup


def digest(key):
    return hashlib.sha256(key.encode()).digest()


class ArchivePlan(unittest.TestCase):
    def test_path_is_not_a_filename_guess(self):
        a = encode_route("2026/01/서울 +Case.jpg.webp")
        b = encode_route("2026/01/서울 +Case.jpg.webp")
        self.assertEqual(a[0], b[0])
        self.assertNotEqual(a[1], b[1])
        self.assertTrue(a[1].endswith("%20%2BCase.jpg.webp"))
        self.assertNotEqual(a[0], encode_route("2026/01/서울 +case.jpg.webp")[0])
        for bad in (
            "../a.jpg",
            "2025/13/image.png",
            "2025/12/../../etc/passwd",
            "2025/12/.env",
            "2026/05/a\\b.jpg",
            "2026/05/file.php",
            "2026/05/.hidden.png",
            "2026/05/a\x00.png",
        ):
            with self.subTest(p=bad), self.assertRaises(CatalogError):
                encode_route(bad)

    def test_shared_image_stays_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            sql = create(Path(tmp) / "test.sqlite")
            for path, hash_, size, action in [
                ("x", "a", 50, "review"),
                ("y", "a", 50, "keep"),
                ("z", "a", 50, "original"),
                ("p", "b", 10, "original"),
                ("q", "b", 10, "review"),
                ("r", None, 43, "keep"),
            ]:
                insert(sql, digest(path), size, digest(hash_) if hash_ else None, "png", action, [])
            finalize(sql)
            result = summary(sql)
            self.assertEqual(result["dedupBytes"], 110)
            self.assertEqual(result["offloadBytes"], 10)
            self.assertEqual(result["reviewArchiveBytes"], 60)
            self.assertEqual(lookup(sql, digest("x"))["object_policy"], "keep")
            self.assertEqual(lookup(sql, digest("p"))["object_policy"], "review")
            self.assertEqual(lookup(sql, digest("y"))["digest"], digest("a"))
            sql.close()

    def test_no_new_or_unknown_or_shared_owner_is_marked_for_offload(self):
        tags = {17, 3}
        self.assertEqual(classify(True, False, {3}, tags), "review")
        self.assertEqual(classify(True, False, {3, 6}, tags), "keep")
        self.assertEqual(classify(False, True, {17}, tags), "hold")
        self.assertEqual(classify(False, False, {3}, tags), "original")
        self.assertEqual(classify(True, False, set(), tags), "keep")

    def test_contradictory_objects_are_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = create(Path(tmp) / "test.sqlite")
            insert(c, digest("x"), 12, digest("a"), "png", "keep", [])
            insert(c, digest("y"), 13, digest("a"), "png", "review", [])
            with self.assertRaises(CatalogError):
                finalize(c)
            c.close()


if __name__ == "__main__":
    unittest.main()
