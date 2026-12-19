"""Synthetic feed comparison without a database or network."""

import unittest
from copy import deepcopy

from verify_lists import BASE, feed_cases, verify_feed

ROUTE = "/tag/%ED%95%9C%EA%B8%80/"
PATH = "/car/news/"
LINK = BASE + PATH
STAMP = "2025-01-02T03:04:05+09:00"
ROW = ("7", PATH, "편집팀", '오늘은 "서울"...', 1735754645, 5)
ATOM = f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:thr="http://purl.org/syndication/thread/1.0">
<title>한글 – 이콘밍글</title><id>{BASE}{ROUTE}feed/atom/</id>
<link rel="self" href="{BASE}{ROUTE}feed/atom/"/><entry><title>오늘은 “서울”…</title>
<link rel="alternate" href="{LINK}"/><id>{BASE}/?p=7</id><published>{STAMP}</published>
<author><name>편집팀</name></author><thr:total>5</thr:total><content>본문</content></entry></feed>"""
RSS = f"""<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"
xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/"
xmlns:slash="http://purl.org/rss/1.0/modules/slash/"><channel><title>한글 – 이콘밍글</title>
<atom:link rel="self" href="{BASE}{ROUTE}feed/"/><item><title>오늘은 “서울”…</title>
<link>{LINK}</link><guid isPermaLink="false">{BASE}/?p=7</guid>
<pubDate>Wed, 01 Jan 2025 18:04:05 +0000</pubDate><dc:creator>편집팀</dc:creator>
<slash:comments>5</slash:comments><content:encoded>본문</content:encoded></item></channel></rss>"""


class Collections(unittest.TestCase):
    def test_issue_position_never_contains_the_article(self):
        from verify_lists import XML, feed_problem

        try:
            XML.fromstring(b"<item>\nprivate\x08</item>")
        except XML.ParseError as exc:
            self.assertEqual(feed_problem(exc), "xml-4-2-7")
        else:
            self.fail("invalid XML accepted")
        self.assertEqual(feed_problem(ValueError("hidden sample")), "invalid-data")
        self.assertEqual(feed_problem(ConnectionResetError("hidden sample")), "transport")
        self.assertEqual(feed_problem(ValueError("HTTP-503")), "HTTP-503")
        self.assertEqual(feed_problem(ValueError("identity")), "identity")

    def test_never_repair_the_received_xml_in_the_verifier(self):
        from xml.etree.ElementTree import ParseError

        for atom, doc in ((False, RSS), (True, ATOM)):
            path = ROUTE + ("feed/atom/" if atom else "feed/")
            doc = doc.replace("서울", "서 울")
            row = (*ROW[:3], ROW[3].replace("서울", "서\x08울"), *ROW[4:])
            verify_feed(doc.encode(), path, atom, [row])
            for broken in ("악\x08성", "앞\u001f뒤", "한\uffff글"):
                with self.assertRaises(ParseError):
                    verify_feed(doc.replace("본문", broken).encode(), path, atom, [row])

    def test_filtered_first_fifty_in_both_modes(self):
        posts = [(f"/car/{k}/".encode(), str(k).encode()) for k in range(1, 71)]
        lists = {("tag", ROUTE): posts, ("home", "/"): posts, ("date", "/2025/"): posts}
        ledger = {number: (number.decode(), path.decode(), *ROW[2:]) for path, number in posts}
        ledger[b"2"] = None
        original = deepcopy(lists)
        plain, atom = list(feed_cases(lists, ledger, False))
        self.assertEqual(plain[:2], ("tag", ROUTE + "feed/"))
        self.assertEqual(atom[:2], ("tag", ROUTE + "feed/atom/"))
        self.assertEqual(plain[2], atom[2])
        self.assertEqual([int(t[0]) for t in plain[2]], [1] + list(range(3, 52)))
        self.assertEqual(lists, original)

    def test_links_author_time_comment_count_title_and_guid(self):
        for atom, doc in [(False, RSS), (True, ATOM)]:
            path = ROUTE + ("feed/atom/" if atom else "feed/")
            verify_feed(doc.encode(), path, atom, [ROW])
            padded = (*ROW[:3], "\u00a0" + ROW[3] + " ", *ROW[4:])
            verify_feed(doc.encode(), path, atom, [padded])
            with self.assertRaisesRegex(ValueError, "headline"):
                verify_feed(doc.replace("“서울”", "”서울“").encode(), path, atom, [ROW])
            with self.assertRaisesRegex(ValueError, "headline"):
                verify_feed(doc.replace("오늘은 ", "오늘은  ").encode(), path, atom, [ROW])
            for key in (
                "?p=7",
                "편집팀",
                "서울",
                "03:04:05" if atom else "18:04:05",
                ">5<",
                ROUTE,
                LINK,
                "본문",
            ):
                broken = doc.replace(
                    key,
                    {"본문": "", ">5<": ">9<", "18:04:05": "18:04:06", "03:04:05": "03:04:06"}.get(
                        key, "9"
                    ),
                )
                with self.assertRaises(ValueError):
                    verify_feed(broken.encode(), path, atom, [ROW])
            with self.assertRaises(ValueError):
                verify_feed(doc.encode(), path, atom, [ROW, ROW])


if __name__ == "__main__":
    unittest.main()
