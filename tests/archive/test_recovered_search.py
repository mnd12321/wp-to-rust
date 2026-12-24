"""Shared search invariants for tunnel and isolated reader tests."""

import unittest

from recovered_search import feed_entries
from verify_search import search_path, verify_page


def single(amp=False, later=False):
    path = "/?s=EV"
    link = "canonical" if amp else "amphtml"
    url = "https://econmingle.com" + path + ("" if amp else "&amp;amp=1")
    marker = '<link rel="next" href="#next">' if later else ""
    return path, (
        ("<html amp>" if amp else "<html>")
        + '<head><meta name="robots" content="noindex">'
        + f'<link rel="{link}" href="{url}">'
        + marker
        + '</head><a class="card hero" href="/car/test/" data-story="17">'
    ).encode()


class SearchPage(unittest.TestCase):
    def test_feed_matches_use_retained_paths_and_skip_non_search_routes(self):
        # Excluded posts do not reduce the 50-slot limit. Only valid,
        # unscoped terms have a corresponding search feed.
        records = {i: [i, "/car/example/"] for i in range(60)}
        records[3] = None
        keys = [("1% 차", ""), ("차", "car"), ("\\", ""), ("단어", "")]
        rows = {0: list(range(60)), 1: [1, 2], 2: [9], 3: []}
        output = list(feed_entries(keys, rows, records))
        self.assertEqual(
            [path for path, _, _ in output],
            [
                "/search/1%25%20%EC%B0%A8/feed/rss2/",
                "/search/1%25%20%EC%B0%A8/feed/atom/",
            ],
        )
        self.assertEqual([atom for _, atom, _ in output], [False, True])
        for _, _, selected in output:
            self.assertEqual([r[0] for r in selected], [i for i in range(51) if i != 3])

    def test_literal_and_category(self):
        self.assertEqual(search_path("금리", "", 1), "/?s=%EA%B8%88%EB%A6%AC")
        self.assertEqual(search_path("1%", "car", 3), "/category/car/page/3/?s=1%25")
        self.assertEqual(search_path("\\_", "", 1), "/?s=%5C_")

    def test_noindex_and_membership_and_amp_pair(self):
        for amp in (False, True):
            path, body = single(amp)
            verify_page(path, [17], 1, amp, 200, body)
            for raw in [
                body.replace(b"noindex", b"index"),
                body.replace(b"noindex", b"index") + b"<p>noindex</p>",
                body.replace(b"noindex", b"index,noindex"),
                body.replace(b"</head>", b'<meta name="robots" content="index"></head>'),
                body.replace(b'17"', b'14"'),
                body.replace(b"?s=EV", b"?s=a"),
                single(not amp)[1],
                single(amp, True)[1],
            ]:
                with self.assertRaises(AssertionError):
                    verify_page(path, [17], 1, amp, 200, raw)
            with self.assertRaises(AssertionError):
                verify_page(path, [17], 1, amp, 404, body)
            verify_page(path, [], 1, amp, 404, b"absent")
            with self.assertRaises(AssertionError):
                verify_page(path, [], 1, amp, 404, b'<link rel="canonical" href="/">')
            with self.assertRaises(AssertionError):
                verify_page(path, [], 1, amp, 503, b"absent")
