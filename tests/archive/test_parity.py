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
    def test_increment_proves_only_approved_comment_count_changed(self):
        from parity import check_previous

        head = document()
        head.values[0]["commentCount"] = 0
        baseline = {4: core(head), 7: core(document())}
        head.values[0]["commentCount"] = 2
        counts = {4: (0, 2)}
        current = core(head, approval=counts[4])
        self.assertEqual(head.values[0]["commentCount"], 2)
        self.assertEqual(current["schema"], digest(head.values))
        self.assertNotEqual(current["schema"], baseline[4]["schema"])
        both = {4: current, 7: baseline[7], 9: core(document(title="신규"))}
        check_previous(baseline, both, counts)
        for moved in ({}, {7: (0, 2)}, {4: (0, 1)}, {4: (1, 2)}, {9: (0, 2)}):
            with self.assertRaises(ValueError):
                check_previous(baseline, both, moved)

        # Even an untracked JSON-LD property must still change the full proof.
        head.values[0]["extra"] = "new"
        altered = core(head, approval=counts[4])
        self.assertEqual(altered["story.headline"], current["story.headline"])
        for bad in (
            altered,
            core(head),
            dict(current, feeds=digest("changed")),
            dict(current, schema=altered["schema"]),
            dict(current, schema=baseline[4]["schema"]),
            baseline[4],
        ):
            with self.assertRaises(ValueError):
                check_previous(baseline, {**both, 4: bad}, counts)
        with self.assertRaises(ValueError):
            check_previous(baseline, {4: current}, counts)

    def test_comment_count_requires_integer_growth_and_exact_target(self):
        head = document()
        for count, prior, expected in (
            (True, 0, 1),
            (1.0, 0, 1),
            (3, True, 3),
            (1, -1, 1),
            (0, 0, 0),
            (3, 2, 1),
            (1, 0, 2),
            (1, 0, True),
        ):
            head.values[0]["commentCount"] = count
            with self.assertRaises(ValueError):
                core(head, approval=(prior, expected))
        del head.values[0]["commentCount"]
        with self.assertRaises(ValueError):
            core(head, approval=(0, 1))

    def test_increment_proof_is_mandatory_only_for_identified_older_stories(self):
        head = document()
        head.values[0]["commentCount"] = 5
        changed = core(head, approval=(4, 5))
        other = core(head)
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            for mode in ("http", "release"):
                writer = Evidence(mode, folder, updates={4})
                with self.assertRaises(AssertionError):
                    writer.add(4, other)
                with self.assertRaises(AssertionError):
                    writer.add(9, changed)
                writer.add(9, other)
                with self.assertRaises(AssertionError):
                    writer.finish(1)
                writer.add(4, changed)
                writer.finish(2)
            self.assertEqual(compare(folder, 2, updates={4}), {4: changed, 9: other})
            for untrusted in (set(), {9}, {4, 88}):
                with self.assertRaises(AssertionError):
                    compare(folder, 2, updates=untrusted)

    def test_following_increment_checks_the_same_approval_proof(self):
        from unittest.mock import patch

        import additions

        head = document()
        head.values[0]["commentCount"] = 4
        before = {1: core(head)}
        head.values[0]["commentCount"] = 6
        now = core(head, approval=(4, 6))
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            for mode in ("http", "release"):
                writer = Evidence(mode, folder, updates={1})
                writer.add(1, now)
                writer.add(2, core(document(title="신규")))
                writer.finish(2)
            with (
                patch.object(additions, "original_counts", return_value={1: 4}),
                patch.object(additions, "additions", return_value=[{"article": 1}] * 2) as ledger,
            ):
                rows, changed = additions.compare_increment(folder, before, {2})
                self.assertEqual((rows[1], changed), (now, 1))
                ledger.assert_called_with(folder.parent)
                for wrong in [{1}, {3}]:
                    with self.assertRaises(ValueError):
                        additions.compare_increment(folder, before, wrong)
                ledger.return_value = [{"article": 1}]
                with self.assertRaises(ValueError):
                    additions.compare_increment(folder, before, {2})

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
