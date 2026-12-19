"""Synthetic evidence for publication after an earlier scheduled revision."""

import unittest
from copy import deepcopy
from datetime import datetime

from increment import ORIGIN, confirm, pair, read_map, routes
from publication import digest
from snapshot_diff import index
from target import TransferError
from test_snapshot_diff import item, thread

PATH = "/news/article-1/"
PHOTO = "/wp-content/uploads/2025/01/a.jpg"
WHEN = "2025-01-02T00:00:01Z"
ARTICLE = f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
 xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
 <url><loc>{ORIGIN}{PATH}</loc><lastmod>{WHEN}</lastmod>
 <image:image><image:loc>{ORIGIN}{PHOTO}</image:loc></image:image></url></urlset>"""
NEWS = f"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
 xmlns:n="http://www.google.com/schemas/sitemap-news/0.9">
 <url><loc>{ORIGIN}{PATH}</loc><n:news><n:publication_date>{WHEN}</n:publication_date>
 <n:title>테스트 기사</n:title></n:news></url></urlset>"""


def records():
    before = dict(item(), comments=0, published=WHEN)
    before["meta"]["_thumbnail_id"] = "4"
    fields = {k: before[k] for k in ("id", "published", "modified", "guid")}
    source = "unmodified source"
    photo = dict(kind="image", asset=4, variant=PHOTO, sourceKey=digest("1/0/" + source))
    doc = dict(
        title=before["title"],
        author=before["author"],
        category="news",
        slug="article-1",
        tags=["사회"],
        categories=["news"],
        featured=4,
        blocks=[photo],
    )
    p = dict(
        **fields,
        path=PATH,
        hash=digest(source),
        source=[source],
        doc=doc,
        hold=False,
        searchReview=False,
    )
    return [{"added": [1]}, index([before]), [dict(before, body=source)], [p], [thread(n=0)]]


def parse(xml):
    return read_map(xml.encode())


class Evidence(unittest.TestCase):
    def test_binding(self):
        cases = records()
        items, comments = confirm(*cases)
        self.assertEqual(list(items), [1])
        self.assertEqual(comments, [dict(article=1, total=0, open=True, items=[])])
        for index_, row in [
            (0, {}),
            (0, {"added": [1], "sha": [2]}),
            (0, {"added": [2]}),
            (4, []),
            (4, [thread(n=0)] * 2),
            (4, [thread()]),
            (3, []),
            (2, []),
        ]:
            broken = deepcopy(cases)
            broken[index_] = row
            with self.assertRaises(TransferError):
                confirm(*broken)

    def test_detect_new_content_and_projection_changes(self):
        for n, fields in (
            (2, dict(body="now changed")),
            (2, dict(comments=2)),
            (2, dict(excerpt="different")),
            (3, dict(guid="other")),
            (3, dict(modified=WHEN)),
            (3, dict(hash=digest("other"))),
            (3, dict(path="/news/other/")),
            (4, dict(state="unknown")),
        ):
            broken = records()
            broken[n][0].update(fields)
            with self.assertRaises(TransferError):
                confirm(*broken)
        for changes in [dict(tags=[]), dict(featured=5), dict(author="다른 기자"), dict(categories=[])]:
            broken = records()
            broken[3][0]["doc"].update(changes)
            with self.assertRaises(TransferError):
                confirm(*broken)

    def test_archive_addresses_require_an_original_id(self):
        post = records()[3][0]
        selected = routes([post], [dict(id=4, path=PHOTO, thumb=PHOTO)])
        self.assertEqual(list(selected.values()), [PHOTO])
        with self.assertRaises(TransferError):
            routes([post], [])
        with self.assertRaises(TransferError):
            routes([post], [dict(id=8, path=PHOTO, thumb=PHOTO)])

    def test_map_alignment_requires_real_publication_and_local_media(self):
        post = records()[3][0]
        now = datetime.fromisoformat(WHEN)
        old, new = parse(ARTICLE), parse(NEWS)
        result = pair(post, old, new, now)
        self.assertEqual(result["images"], [PHOTO])
        self.assertEqual(len(result["keys"][0]), 64)
        bad = [
            ({}, new),
            (old, {}),
            (parse(ARTICLE.replace(WHEN, post["modified"])), new),
            (parse(ARTICLE.replace(ORIGIN + PHOTO, "https://other.invalid" + PHOTO)), new),
            (old, parse(NEWS.replace(WHEN, post["modified"]))),
        ]
        for x, y in bad:
            with self.assertRaises(TransferError):
                pair(post, x, y, now)
        self.assertEqual(pair(post, old, {}, datetime.fromisoformat("2025-01-04T00:00:01Z")), result)
        with self.assertRaises(TransferError):
            pair(post, old, new, datetime.fromisoformat("2025-01-04T00:00:01Z"))

    def test_no_repeated_or_external_xml_entries(self):
        node = ARTICLE[ARTICLE.index("<url>") : ARTICLE.index("</url>") + 6]
        for s in [
            ARTICLE.replace("</urlset>", node + "</urlset>"),
            ARTICLE.replace(ORIGIN, "https://other.invalid"),
            "<!DOCTYPE urlset>" + ARTICLE,
            ARTICLE.replace("urlset", "wrong"),
        ]:
            with self.assertRaises(TransferError):
                parse(s)


if __name__ == "__main__":
    unittest.main()
