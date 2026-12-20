import hashlib
import unittest

from verify_pictures import decode_receipt

PATH = "/wp-content/uploads/2026/03/photo%20name.jpg"
DIGEST = hashlib.sha256(b"hello").hexdigest()
BASE = [PATH, DIGEST, "5", "image/jpeg", "registered"]


class OriginalAddresses(unittest.TestCase):
    def test_saved_media_includes_review_and_alias(self):
        for kind in ("registered", "recovered"):
            self.assertEqual(
                decode_receipt("|".join([*BASE[:4], kind]), True), (PATH, DIGEST, 5, "image/jpeg", kind)
            )

    def test_zero_and_svg_limited_to_the_static_list(self):
        for name, media, size in [("file.png", "image/png", "0"), ("file.svg", "image/svg+xml", "21")]:
            row = [PATH.rsplit("/", 1)[0] + "/" + name, DIGEST, size, media, "static"]
            self.assertEqual(decode_receipt("|".join(row), True)[2], int(size))
            for kind in ("registered", "recovered"):
                with self.assertRaises(RuntimeError):
                    decode_receipt("|".join([*row[:4], kind]), True)

    def test_reject_paths_before_dispatch(self):
        for value in [
            "/other/a.jpg",
            "https://other.com/" + PATH,
            PATH + "#x",
            PATH + "?arg=1",
            PATH + "\n",
            PATH + "|x",
            PATH + "%2",
            PATH[:-3] + "exe",
            PATH + "/../a.jpg",
            PATH + "/%2E%2E/a.jpg",
            PATH + "/%2F.jpg",
            PATH + "/%00.jpg",
        ]:
            with self.assertRaises(RuntimeError):
                decode_receipt("|".join([value, *BASE[1:]]), True)

    def test_validate_size_hash_and_type(self):
        for n, v in [
            (2, "-1"),
            (2, "0"),
            (2, "67108865"),
            (2, "z"),
            (1, "0" * 63),
            (3, "image/png"),
            (4, "other"),
        ]:
            with self.assertRaises(RuntimeError):
                decode_receipt("|".join([*BASE[:n], v, *BASE[n + 1 :]]), True)

    def test_alternatives_are_still_strict(self):
        p = PATH + ".webp"
        self.assertEqual(
            decode_receipt("|".join([p, *BASE[1:3]]), False), (p, DIGEST, 5, "image/webp", "choice")
        )
        for row in (BASE[:3], BASE):
            with self.assertRaises(RuntimeError):
                decode_receipt("|".join(row), False)
