import unittest

from video_schema import ORIGIN, TransferError, bind, fingerprint


class SchemaBinding(unittest.TestCase):
    def setUp(self):
        self.video = {"id": 7, "token": "a" * 64, "path": "/news/test/", "source": "b" * 64}
        self.head = {"canonical": ORIGIN + self.video["path"], "title": "영상 기사"}
        self.graph = {"identifier": "#schema-81", "video": "#schema-91", "hasKeywords": False}
        self.proof = {
            "canonical": fingerprint(self.head["canonical"]),
            "title": fingerprint(self.head["title"]),
            "facts": {
                "id": fingerprint(self.head["canonical"] + self.graph["identifier"]),
                "keywords": fingerprint([]),
            },
        }

    def bind(self, **updates):
        details = {
            "canonical": self.proof["canonical"],
            "title": self.proof["title"],
            "fields": {**self.graph, **updates},
        }
        return bind(self.video, self.head, self.proof, details)

    def test_pair(self):
        self.assertEqual(self.bind(), {**self.video, "article": 81, "clip": 91, "hasKeywords": False})

    def test_unsigned_reused_and_other_paths(self):
        for kwargs in [
            {"video": "#schema-81"},
            {"video": "#schema-08"},
            {"video": "/file#schema-91"},
            {"video": "#schema-91?x"},
            {"video": "#schema-2147483648"},
            {"identifier": "#schema-92"},
            {"hasKeywords": 1},
            {"hasKeywords": True},
        ]:
            with self.subTest(case=kwargs), self.assertRaises(TransferError):
                self.bind(**kwargs)
        self.video["path"] = "/news/unrelated/"
        with self.assertRaises(TransferError):
            self.bind()

    def test_stale_or_ambiguous(self):
        for k in ["canonical", "title"]:
            self.setUp()
            self.proof[k] = fingerprint("other")
            with self.assertRaises(TransferError):
                self.bind()


if __name__ == "__main__":
    unittest.main()
