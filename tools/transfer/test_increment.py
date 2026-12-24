"""Synthetic evidence for publication after an earlier scheduled revision."""

import unittest
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from increment import (
    ORIGIN,
    archived_description,
    confirm,
    pair,
    read_map,
    reference_for,
    routes,
    verify_sharing,
)
from publication import digest
from snapshot_diff import index
from target import TransferError
from test_search_reference import sample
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

    def test_preserve_only_a_proven_automatic_word_boundary(self):
        before = "가" * 155
        identical = before + " 물가전망 다음 문장"
        doc = dict(blocks=[dict(kind="paragraph", html=identical)], seoDescription="", excerpt="")
        post = dict(doc=doc, searchReview=False)
        self.assertEqual(archived_description(post, before), before)
        self.assertNotIn("archivedDescription", post)
        self.assertEqual(doc["seoDescription"], "")
        for field in ("seoDescription", "excerpt"):
            self.assertIsNone(
                archived_description(dict(post, doc=dict(doc, **{field: "직접 작성"})), before)
            )
        self.assertIsNone(archived_description(dict(post, searchReview=True), before))
        self.assertIsNone(archived_description(post, before[:-1]))
        for text in (
            identical.replace("물가", "연간물가"),
            identical.replace("물가", ""),
            before,
            before + " 한 단어 뒤",
            "라" + identical[1:],
        ):
            self.assertIsNone(
                archived_description(
                    dict(post, doc=dict(doc, blocks=[dict(kind="paragraph", html=text)])), before
                )
            )
        self.assertIsNone(
            archived_description(
                dict(post, doc=dict(doc, blocks=[dict(kind="heading", html=identical)])), before
            )
        )
        unsafe = before[:-6] + "%test%"
        self.assertIsNone(
            archived_description(
                dict(
                    post,
                    doc=dict(doc, blocks=[dict(kind="paragraph", html=unsafe + " 물가전망 다른 문장")]),
                ),
                unsafe,
            )
        )

    def test_prove_the_sharing_photo_without_replacing_the_cover(self):
        post, head, _, images = sample()
        reference = reference_for(post, head, images)
        pic = reference["picture"]
        self.assertEqual(reference["defaults"], {})
        self.assertNotEqual(images[7]["path"], pic["path"])
        self.assertEqual((pic["featured"], pic["width"], pic["height"]), (7, 1024, 768))
        entry = SimpleNamespace(
            action="keep", fingerprint=pic["key"], path=pic["wire"], owners=[[7, "large", 1024, 768]]
        )
        selected = dict(post, reference=reference)
        self.assertIn(pic["key"], routes([selected], [dict(images[7], id=7, thumb=images[7]["path"])]))
        with (
            patch("increment.checked_catalog", return_value=["synthetic"]),
            patch("increment.open_catalog"),
        ):
            verify_sharing([selected], [entry])
            for owner in [
                [8, "large", 1024, 768],
                [7, "original", 1024, 768],
                [7, "large", 1024, 769],
                [7, "webp:large", 1024, 768],
            ]:
                entry.owners = [owner]
                with self.assertRaises(TransferError):
                    verify_sharing([selected], [entry])
        self.assertNotIn("reference", post)
        self.assertEqual(images[7]["width"], 2048)
        head["twitter:image"] = "https://example.invalid/other"
        with self.assertRaises(TransferError):
            reference_for(post, head, images)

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
