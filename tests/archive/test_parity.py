"""Offline controls for the release / HTTP comparison. No network or database."""

import copy
import tempfile
import unittest
from pathlib import Path

from parity import Evidence, compare, core, digest
from search import Head


def document(extra="", suffix="", robots="index", title="기사"):
    return Head(
        f"<html><head><title>{title}</title>"
        '<meta name="description" content="가나다&#32;123">'
        '<meta property="article:tag" content="여름">'
        '<meta property="article:tag" content="가을">'
        f'<meta name="robots" content="{robots}">'
        '<link rel="canonical" href="https://example.test/test/">'
        '<script type="application/ld+json">{"@type":"NewsArticle","headline":"기사"}</script>'
        + extra
        + "</head><body>"
        + suffix
    )


class ParityTests(unittest.TestCase):
    def test_profile_differences_and_tags(self):
        release = document(
            '<meta name="google-site-verification" content="EXAMPLE">'
            '<link rel="amphtml" href="/?amp=1"><script src="https://example.test/ads"></script>'
        )
        private = document(robots="noindex,nofollow", suffix='<link rel="canonical" href="/">')
        self.assertEqual(core(release), core(private))
        self.assertEqual(core(release)["description"], digest("가나다 123"))
        self.assertNotIn("EXAMPLE", repr(core(release)))
        self.assertNotIn("가나다", repr(core(release)))
        self.assertNotEqual(core(document(title="기사2")), core(private))
        self.assertNotEqual(
            core(document('<meta property="article:tag" content="연재">')), core(private)
        )
        self.assertNotEqual(
            core(document('<meta property="og:image:alt" content="본문">')), core(private)
        )
        changed = copy.deepcopy(private)
        changed.values[0]["headline"] = "다름"
        self.assertNotEqual(core(changed), core(private))

    def test_structured_evidence_is_mandatory_and_opaque(self):
        record = core(document())
        self.assertEqual(record["story.headline"], digest("기사"))
        with tempfile.TemporaryDirectory() as root:
            target = Evidence("http", Path(root))
            for value in ("raw", None):
                altered = dict(record)
                if value:
                    altered["story.headline"] = value
                else:
                    del altered["story.headline"]
                with self.assertRaises(AssertionError):
                    target.add(1, altered)
            target.add(1, record)

    def test_reject_hidden_duplicate(self):
        for extra in [
            '<link rel="canonical" href="/another/">',
            "<title>기사</title>",
            '<meta name="description" content="가나다 123">',
            '<meta name="Description" content="다른값">',
            '<meta property="og:url" content="a"><meta property="og:url" content="b">',
            '<meta name="robots" content="noindex">',
        ]:
            with self.subTest(x=extra), self.assertRaisesRegex(AssertionError, "Duplicate"):
                core(document(extra))
        core(document('<link rel="icon" href="a"><link rel="icon" href="b">'))

    def test_incomplete_different_and_complete(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            http = Evidence("http", folder)
            release = Evidence("release", folder)
            a = core(document())
            b = core(document(title="바뀜"))
            http.add(4, a)
            with self.assertRaises(AssertionError):
                http.add(4, a)
            with self.assertRaises(AssertionError):
                http.finish(2)
            self.assertEqual(list(folder.iterdir()), [])
            http.add(9, b)
            http.finish(2)
            release.add(9, b)
            release.add(4, a)
            release.finish(2)
            self.assertEqual(len(compare(folder, 2)), 2)
            self.assertTrue(all(p.stat().st_mode & 0o077 == 0 for p in folder.iterdir()))
            mismatch = Evidence("release", folder)
            mismatch.add(4, b)
            mismatch.add(9, b)
            mismatch.finish(2)
            with self.assertRaisesRegex(AssertionError, "article 4"):
                compare(folder, 2)


if __name__ == "__main__":
    unittest.main()
