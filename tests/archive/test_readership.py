import hashlib
import json
import unittest

from readership import Summary, token


class History(unittest.TestCase):
    def test_only_replay_enrolled_slots_with_matching_inventory(self):
        from verify_readership import resolve

        origins = {token("/x/"): "/x/"}
        records = {token("/x/"): "article"}
        manifest = dict(
            identity=hashlib.sha256(token("/x/").encode()).hexdigest(),
            inventory=dict(article=1),
            matched=dict(article=dict(missing=1, server=2)),
            targets=[[0, True, 1, 2]],
        )
        self.assertEqual(resolve(manifest, records, origins), [("article", "/x/", True)])
        for patch in [
            dict(identity="b" * 64),
            dict(targets=[[1, False, 1, 2]]),
            dict(targets=[[0, 1, 1, 2]]),
            dict(targets=[[0, True, 1, 1]]),
            dict(targets=[[0, True, 1, 1], [0, True, 0, 1]]),
            dict(targets=[[0, True, -2, 5]]),
        ]:
            with self.assertRaises(ValueError):
                resolve(dict(manifest, **patch), records, origins)

    def test_document_rules_depend_on_kind_not_status_only(self):
        from verify_readership import canonical

        self.assertIsNone(canonical("tag", "/tag/ev/", False))
        self.assertIsNone(canonical("home", "/page/2/", False))
        self.assertEqual(canonical("home", "/", False), "/")
        self.assertEqual(canonical("tag", "/tag/ev/", True), "/tag/ev/")
        self.assertEqual(canonical("author", "/author/kim/", False), "/author/kim/")
        self.assertEqual(canonical("comment_page", "/car/new/comment-page-2/", True), "/car/new/")

    def test_normalization_keeps_queries_out(self):
        self.assertEqual(token("/tag/%ed%95%9c/"), token("/tag/한/"))
        self.assertNotEqual(token("/tag/a+b/"), token("/tag/a b/"))
        self.assertNotEqual(token("/tag/a/"), token("/tag/a/amp/"))
        for bad in ["/tag/x/?foo", "//x", "/%2Ffoo", "/%3Fq/", "/%00", "/x/../", "/%", "/%ff/"]:
            self.assertIsNone(token(bad))

    def test_report_contains_only_matching_public_route_counts(self):
        registry = {token("/tag/과학/"): "tag", token("/a/"): "article"}
        report = Summary(registry)
        for path, status in [
            ("/tag/%EA%B3%BC%ED%95%99/", 200),
            ("/tag/과학/", 304),
            ("/tag/과학/", 502),
            ("/a/?s=private", 200),
            ("/a/?utm=private", 200),
            ("/a/?amp=1", 200),
            ("/a/", 404),
            ("/hidden-user", 200),
            ("/wp-admin/", 200),
        ]:
            report.add(
                f'private - - [19/Dec/2026:10:13:00 +0900] "GET {path} HTTP/2.0" {status} 0 "private" "private"'.encode()
            )
        rows = report.failures()
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            [
                (registry[sorted(registry)[n]], amp, gone, errors)
                for n, amp, gone, errors in sorted(rows, key=lambda r: r[2])
            ],
            [("tag", False, 0, 1), ("article", False, 1, 0)],
        )
        data = report.result()
        self.assertEqual(data["tag"], dict(unique=1, ok=2, server=1))
        self.assertEqual(data["article"], dict(unique=1, missing=1, amp=1, ok=1))
        for word in ("private", "hidden", "admin", "과학", "2026", *registry):
            self.assertNotIn(word, json.dumps(data, ensure_ascii=False))
