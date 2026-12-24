import unittest
from analyze import Asset, Media, cost, stage, classify, StoredImages
from pathlib import Path
from unittest.mock import patch
import tempfile


def file(n, h, ino, links=1):
    return Asset(n, 4096, ino, links, 123, "png", None, None, h)


class Accounting(unittest.TestCase):
    def test_article_images_require_exactly_one_source(self):
        parser = StoredImages()
        parser.feed('<IMG SRC="a.jpg"><img src="b.jpg?a=1&amp;b=2"/><p>plain</p>')
        parser.close()
        self.assertEqual(parser.sources, ["a.jpg", "b.jpg?a=1&b=2"])
        for bad in ['<img>', '<img src>', '<img src="">','<img src="a" src="b">']:
            with self.assertRaises(ValueError):
                StoredImages().feed(bad)

    def test_same_length_different_bytes(self):
        members = {1: file(10, "a", 1), 2: file(10, "b", 2), 3: file(50, None, 3)}
        self.assertEqual(cost(members, set(), True), (3, 70, 12288))

    def test_dont_double_count_duplicated_orphans(self):
        members = {1: file(10, "a", 1), 2: file(10, "a", 2), 3: file(60, None, 3), 4: file(30, "c", 4)}
        one = stage(members, [("unreferenced", {1, 3}), ("old_originals", {2, 3}), ("sizes", {3, 4})])
        self.assertEqual([m["extraBytes"] for m in one], [10, 60, 10, 30])
        self.assertEqual(one[-1]["savedBytes"], 110)

    def test_existing_hardlinks_are_not_savings(self):
        members = {1: file(10, "a", 1, 2), 2: file(10, "a", 1, 2), 3: file(60, None, 3)}
        self.assertEqual(stage(members, [("one", {1})])[0]["extraBytes"], 0)
        self.assertEqual(stage(members, [("one", {1})])[1]["extraBytes"], 0)

    def test_empty_file_is_never_counted_as_duplicated(self):
        members = {1: file(0, None, 1), 2: file(0, None, 2)}
        self.assertEqual(cost(members, set(), True)[0], 2)


class Evidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 2_000_000_000
        self.old = self.now - 200 * 86400
        self.a, self.b, self.small, self.orig, self.webp = [bytes([v]) * 32 for v in range(1, 6)]
        self.media = {
            1: Media(0, "none", True, self.old, self.a, self.orig, "success", set()),
            2: Media(13, "article", True, self.old, self.b, None, "success", set()),
        }

        def make(n, pos, **kw):
            return Asset(
                n, 4096, pos, 1, self.old, kw.get("ext", "jpg"), kw.get("side"), kw.get("original"), None
            )

        self.files = {
            self.a: make(20, 1, original=self.orig),
            self.b: make(30, 2),
            self.orig: make(200, 3),
            self.small: make(5, 4),
            self.webp: make(3, 5, side=self.small, ext="webp"),
        }

    def rows(self, name):
        if name.name == "refs.tsv":
            for ident, k, kind in (
                (1, self.a, "full"),
                (1, self.orig, "original"),
                (1, self.small, "medium"),
                (2, self.b, "full"),
            ):
                yield str(ident), k.hex(), kind, "8", "8"
        elif name.name == "scaled.tsv.gz":
            yield ["1", self.a.hex(), self.orig.hex(), "5", "5", "2", "20", "12", "12", "2", "200"]
        else:
            raise AssertionError(name)

    def check(self, seen=None, content=None):
        logs = ({"min": self.now - 43200, "max": self.now}, seen or set(), seen or set())
        with (
            patch("analyze.origin", return_value=logs),
            patch("analyze.parts", side_effect=self.rows),
            patch("analyze.DATA", Path(self.temp.name)),
        ):
            return classify(self.files, self.media, content or {}, {})

    def test_webp_request_protects_file_family(self):
        r = self.check({self.webp})
        self.assertEqual(r["usage"]["noRefsNoLogs"]["attachments"], 1)
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)
        self.assertEqual(r["derived"]["noDirect"]["files"], 0)
        self.assertEqual(r["original"]["eligibleRaw"]["files"], 1)

    def test_direct_original_protected(self):
        r = self.check(content={self.orig: {"history"}})
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)
        self.assertEqual(r["original"]["eligibleRaw"]["files"], 0)

    def test_ownership_separate_from_use(self):
        r = self.check()
        self.assertEqual(r["usage"]["strict"]["attachments"], 1)
        self.assertEqual(r["usage"]["stillParented"]["attachments"], 1)
        self.assertEqual(r["usage"]["strict"]["bytes"], 228)
        self.assertEqual(r["fullThenSizes"][2]["savedBytes"], 228)
        self.assertEqual(r["fullThenSizes"][3]["savedBytes"], 258)

    def test_history_id_protects_all_sizes(self):
        self.media[1].labels.add("history")
        r = self.check()
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)
        self.assertEqual(r["usage"]["noRefsNoLogs"]["attachments"], 1)

    def test_recently_edited_size_excludes_old_family(self):
        from dataclasses import replace

        self.files[self.webp] = replace(self.files[self.webp], modified=self.now - 10)
        r = self.check()
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)
        self.assertEqual(r["usage"]["unattached"]["attachments"], 1)

    def test_sidecar_preserves_pre_scaling_original(self):
        from dataclasses import replace

        self.files[self.webp] = replace(self.files[self.webp], side_of=self.orig)
        r = self.check({self.webp})
        self.assertEqual(r["original"]["eligibleRaw"]["files"], 0)
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)

    def test_recent_upload_is_never_strict(self):
        self.media[1].created = self.now - 60 * 60
        self.assertEqual(self.check()["usage"]["strict"]["attachments"], 0)

    def test_failed_optimization_is_held_across_all_estimates(self):
        self.media[1].optimized = "error"
        r = self.check()
        self.assertEqual(r["usage"]["noRefsNoLogs"]["attachments"], 2)
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)
        self.assertEqual(r["usage"]["hold"]["attachments"], 1)
        self.assertEqual(r["simple"][-1]["savedBytes"], 30)
        self.assertEqual(r["fullThenSizes"][-1]["savedBytes"], 30)

    def test_unconfirmed_optimization_protects_entire_family(self):
        self.media[1].optimized = "-"
        r = self.check()
        self.assertEqual(r["fullThenSizes"][-1]["savedBytes"], 30)
        self.assertEqual(r["usage"]["reviewable"]["attachments"], 1)

    def test_non_static_original_is_held(self):
        from dataclasses import replace

        self.files[self.orig] = replace(self.files[self.orig], ext="gif")
        r = self.check()
        self.assertEqual(r["fullThenSizes"][-1]["savedBytes"], 30)
        self.assertEqual(r["original"]["eligibleRaw"]["files"], 0)

    def test_new_and_failed_media_held_back(self):
        self.media[1].created = self.now - 1
        self.media[1].optimized = "error"
        r = self.check()
        self.assertEqual(r["usage"]["strict"]["attachments"], 0)
        self.assertEqual(r["original"]["eligibleRaw"]["files"], 0)


if __name__ == "__main__":
    unittest.main()
