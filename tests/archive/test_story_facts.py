"""Synthetic profiles for structured article migration. Uses no saved stories or network."""

import copy
import unittest

from story_facts import fingerprint, stamp


def document():
    domain = "https://example.test"
    home = {"@id": domain + "/#website", "url": domain}
    url = domain + "/topic/feature/"
    trail = {
        "@id": url + "#breadcrumb",
        "itemListElement": [
            {"position": 1, "item": {"@id": domain}},
            {"position": 2, "item": {"@id": url}},
        ],
    }
    writer = {"@id": domain + "/staff/", "name": "작성자", "url": domain + "/staff/"}
    org = {"@id": domain + "/#publisher", "name": "뉴스"}
    photo = {"@id": domain + "/%ED%95%9C.jpg", "width": "1200", "height": 675}
    page = {
        "@id": url + "#webpage",
        "url": url,
        "isPartOf": {"@id": home["@id"]},
        "breadcrumb": {"@id": trail["@id"]},
        "datePublished": "2026-01-03T12:03:00+09:00",
        "dateModified": "2026-02-03T12:03:00+09:00",
    }
    article = {
        "@type": "NewsArticle",
        "@id": url + "#richSnippet",
        "inLanguage": "ko-KR",
        "author": {"@id": writer["@id"]},
        "publisher": {"@id": org["@id"]},
        "mainEntityOfPage": {"@id": page["@id"]},
        "image": {"@id": photo["@id"]},
        "headline": "취재 &amp;#039;기획&amp;#039;",
        "name": "취재",
        "description": "취재   소식",
        "datePublished": page["datePublished"],
        "dateModified": page["dateModified"],
        "articleSection": "국내",
        "keywords": "서울,공원",
        "copyrightYear": "2026.01.03 12:03",
    }
    original = [{"@graph": [home, trail, writer, org, photo, page, article]}]
    cast = dict(page, isPartOf=dict(home, url=domain + "/"))
    rebuilt = [
        dict(
            article,
            author=writer,
            publisher=org,
            mainEntityOfPage=cast,
            image={"url": domain + "/한.jpg", "width": 1200, "height": 675},
            keywords=["공원", "서울"],
            datePublished="2026-01-03T03:03:00Z",
            copyrightYear=2026,
            headline="취재 '기획'",
            description="취재 소식",
        ),
        dict(
            trail, itemListElement=[{"position": 1, "item": domain + "/"}, {"position": 2, "item": url}]
        ),
    ]
    return original, rebuilt


class Differences(unittest.TestCase):
    def test_equivalent_flat_and_nested(self):
        prev, now = document()
        expected = fingerprint(prev)
        self.assertEqual(fingerprint(now), expected)
        self.assertEqual(len(expected), 24)
        self.assertNotIn(stamp(None), expected.values())
        self.assertEqual(expected["author"], stamp("작성자"))
        self.assertNotIn("example.test", repr(expected))
        self.assertNotIn("취재", repr(expected))
        self.assertEqual(expected["photo"], stamp("https://example.test/한.jpg"))

    def test_detect_field_drift(self):
        prev, now = document()
        expected = fingerprint(prev)
        for name, path, value in (
            ("published", [0, "datePublished"], "2026-01-03T03:04:00Z"),
            ("modified", [0, "dateModified"], "2026-02-03T12:03:00"),
            ("section", [0, "articleSection"], "세계"),
            ("author", [0, "author", "name"], "편집국"),
            ("profile", [0, "author", "url"], "https://example.test/desk/"),
            ("photoSize", [0, "image", "width"], 980),
            ("description", [0, "description"], "취재 소식 1"),
            ("trail", [1, "itemListElement", 0, "position"], 3),
            ("keywords", [0, "keywords"], ["서울"]),
        ):
            updated = copy.deepcopy(now)
            obj = updated
            for k in path[:-1]:
                obj = obj[k]
            obj[path[-1]] = value
            got = fingerprint(updated)
            self.assertEqual({k for k in got if got[k] != expected[k]}, {name})

    def test_flat_positions_require_all_original_paths(self):
        from compare_stories import baseline, differences

        old, now = document()
        home = "https://example.test"
        url = home + "/topic/feature/"
        steps = [home + "/", home + "/category/topic/", url]
        old[0]["@graph"][1]["itemListElement"] = [
            {"position": str(j), "item": {"@id": addr}} for j, addr in enumerate(steps, 1)
        ]
        now[1]["itemListElement"] = [{"position": j, "item": addr} for j, addr in enumerate(steps, 1)]
        heads = {1: {"canonical": url, "title": "제목"}}
        record = {k: stamp(v) for k, v in heads[1].items()}
        record["facts"] = fingerprint(old)
        row = [1, "snapshot", record]
        current = {1: {"story." + k: v for k, v in fingerprint(now).items()}}
        self.assertEqual(differences(current, baseline([row], heads)), {1: []})
        with self.assertRaises(ValueError):
            baseline([row, row], heads)
        with self.assertRaises(ValueError):
            baseline([], heads)
        with self.assertRaises(ValueError):
            baseline([[1, "snapshot", dict(record, title=stamp("새 제목"))]], heads)
        record["facts"]["trail"] = stamp([["1", home + "/"], ["2", url], ["3", url]])
        self.assertEqual(differences(current, baseline([row], heads)), {1: ["trail"]})
        del record["facts"]["author"]
        with self.assertRaises(ValueError):
            baseline([row], heads)
        with self.assertRaises(ValueError):
            baseline([[1, "snapshot", None]], heads)

    def test_only_declared_editorial_differences(self):
        from compare_stories import verify_exceptions

        verify_exceptions({1: [], 2: ["description"]}, {2})
        for example in (
            {1: [], 2: []},
            {1: ["description"], 2: ["description"]},
            {1: [], 2: ["headline", "description"]},
            {1: ["photo"], 2: ["description"]},
        ):
            with self.assertRaises(ValueError):
                verify_exceptions(example, {2})

    def test_missing_conflicting_or_duplicate(self):
        flat, nested = document()
        for data in (
            [],
            nested + [nested[0]],
            flat + [dict(flat[0]["@graph"][0], url="https://example.test/else/")],
        ):
            with self.assertRaises(ValueError):
                fingerprint(data)


if __name__ == "__main__":
    unittest.main()
