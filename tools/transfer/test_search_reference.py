"""No live responses or credentials needed. Run with python3 tools/transfer/test_search_reference.py."""

import unittest

from search_reference import ORIGIN, material, projection, retained
from target import TransferError


def sample():
    text = "수도권 환승망은 내년 3월 개통할 예정이다."
    post = {
        "id": 14,
        "path": "/economy/rail/",
        "hash": "1" * 64,
        "published": "2025-05-01T00:00:00Z",
        "modified": "2025-05-01T00:00:00Z",
        "searchReview": False,
        "doc": {
            "title": "교통망",
            "featured": 7,
            "seoDescription": "",
            "excerpt": "",
            "blocks": [
                {"kind": "paragraph", "html": "첫 문단"},
                {"kind": "paragraph", "html": "<b>수도권</b> 환승망은 내년 3월 개통할 예정이다."},
            ],
        },
    }
    url = ORIGIN + post["path"]
    image = ORIGIN + "/wp-content/uploads/2025/05/rail-1024x768.jpg"
    head = {
        "title": "교통망",
        "twitter:title": "교통망",
        "og:title": "교통망",
        "description": text,
        "og:description": text,
        "twitter:description": text,
        "shortlink": ORIGIN + "/?p=14",
        "canonical": url,
        "og:url": url,
        "amphtml": url + "?amp=1",
        "article:published_time": "2025-05-01T09:00:00+09:00",
        "og:image": image,
        "twitter:image": image,
        "og:image:width": "1024",
        "og:image:height": "768",
        "robots": "follow, index, max-snippet:-1, max-video-preview:-1, max-image-preview:large",
    }
    return (
        post,
        head,
        {"title": "교통망", "description": "첫 문단"},
        {7: {"path": "/wp-content/uploads/2025/05/rail.jpg", "width": 2048, "height": 1536}},
    )


class Reference(unittest.TestCase):
    def test_text_is_copied_only_from_retained_paragraphs(self):
        p, h, now, images = sample()
        row = projection(p, h, now, images)
        self.assertEqual(row["defaults"], {"seoDescription": h["description"]})
        self.assertFalse(row["review"])
        self.assertTrue(row["picture"]["path"].endswith("rail-1024x768.jpg"))
        self.assertEqual(p["doc"]["seoDescription"], "")
        self.assertNotIn("images", row)

    def test_retired_and_stale_text_never_travels(self):
        for text in [
            "AI로 자동 요약한 미확인 설명입니다.",
            "예전에 삭제한 문단에만 있던 하나의 문장입니다.",
            '<img src="https://example.invalid">',
            "%excerpt%",
            "수도권 환승망은 내년 4월 개통할 예정이다.",
        ]:
            p, h, now, images = sample()
            for k in ("description", "og:description", "twitter:description"):
                h[k] = text
            row = projection(p, h, now, images)
            self.assertTrue(row["review"])
            self.assertFalse(row["defaults"])
            self.assertNotIn(text, str(row))
        p, h, now, images = sample()
        p["searchReview"] = True
        self.assertNotIn("seoDescription", projection(p, h, now, images)["defaults"])

    def test_existing_or_deliberately_different_description_not_overwritten(self):
        p, h, now, images = sample()
        p["doc"]["seoDescription"] = "정상 요금 1%~3.5% 적용"
        now["description"] = p["doc"]["seoDescription"]
        row = projection(p, h, now, images)
        self.assertTrue(row["review"])
        self.assertNotIn("seoDescription", row["defaults"])

    def test_title_only_with_same_words_or_publication_suffix(self):
        p, h, now, images = sample()
        for k in ("title", "og:title", "twitter:title"):
            h[k] = "교통망 - 이콘밍글"
        self.assertEqual(projection(p, h, now, images)["defaults"]["seoTitle"], h["title"])
        for k in ("title", "og:title", "twitter:title"):
            h[k] = "다른 문서"
        with self.assertRaises(TransferError):
            projection(p, h, now, images)

    def test_cross_page_untrusted_asset_and_metadata_disagreement(self):
        p, h, now, images = sample()
        for key, value in [
            ("canonical", ORIGIN + "/car/rail/"),
            ("twitter:description", "다른 값"),
            ("shortlink", ORIGIN + "/?p=18"),
            ("robots", "noindex"),
            ("article:published_time", "2025-05-02T00:00:00Z"),
            ("article:modified_time", "2025-05-03T09:00:00+09:00"),
            ("amphtml", ORIGIN + "/car/rail/?amp=1"),
        ]:
            with self.assertRaises(TransferError):
                projection(p, dict(h, **{key: value}), now, images)
        for value in [
            ORIGIN + "/wp-content/uploads/2025/05/%2Fsecret.jpg",
            ORIGIN + "/wp-content/uploads/2025/05/rail.jpg?param",
            "https://example.invalid/logo.png",
            ORIGIN + "/media/logo.png",
        ]:
            with self.assertRaises(TransferError):
                projection(p, dict(h, **{"og:image": value, "twitter:image": value}), now, images)

    def test_never_revive_an_isolated_fragment_or_merge_numbers(self):
        text = "정부는 연구 & 개발 예산을 내년 10월 확정한다."
        block = [
            dict(kind="paragraph", html="<b>정부는</b>&nbsp;연구 &amp; 개발 예산을 내년 10월 확정한다.")
        ]
        self.assertTrue(retained(text, block))
        self.assertFalse(retained(text[4:], block))
        self.assertFalse(retained(text.replace("10월", "1 0월"), block))
        self.assertFalse(retained(text[:-6] + "…", block))
        self.assertFalse(retained(text[:-6], block))
        prefix = "확정한 사업 계획과 진행 상황을 신중히 살펴보기로 했다. " * 5
        long = [dict(kind="paragraph", html=prefix + "핵심은 속도다.")]
        self.assertTrue(retained(prefix.strip(), long))
        self.assertFalse(retained(prefix.strip() + " 핵", long))
        self.assertFalse(retained(text, [dict(kind="legacy", html=text)]))

    def test_paragraph_break_is_a_word_boundary_but_not_a_join(self):
        sentence = "국회는 올해 국토교통위원회 심사 결과와 주민 의견을 공개하기로 했다. " * 4
        for separator in ("<br><br>", "<br/>", "<BR />"):
            block = [{"kind": "paragraph", "html": sentence.rstrip() + separator + "국회 소식이다."}]
            self.assertTrue(retained(sentence.rstrip(), block))
            self.assertFalse(retained(sentence.rstrip() + "국회", block))
            self.assertFalse(retained("국회 소식이다.", block))
        a = "시범 통행료의 상한은 100"
        self.assertFalse(
            retained(a + "000원이다.", [{"kind": "paragraph", "html": a + "<br>000원이다."}])
        )

    def test_only_a_proven_single_paragraph_inside_plain_legacy_containers(self):
        p, h, now, images = sample()
        from publication import digest

        text = h["description"]
        p["doc"]["blocks"] = [dict(kind="legacy", html=text)]
        outer = '<!-- wp:generateblocks/container {"uniqueId":"xyz"} -->\n'
        end = "\n<!-- /wp:generateblocks/container -->"
        content = f"<!-- wp:paragraph -->\n<p>{text}</p>\n<!-- /wp:paragraph -->"
        correct = 2 * outer + content + 2 * end

        def probe(raw, valid=True):
            p["source"] = [raw]
            p["hash"] = digest(raw)
            p["doc"]["blocks"][0]["sourceKey"] = digest(f"{p['id']}/0/{raw}") if valid else "b" * 64
            row = projection(p, h, now, images)
            self.assertEqual(row["review"], not row["defaults"])
            return row["defaults"]

        self.assertFalse(probe(content))
        self.assertFalse(probe(correct, False))
        self.assertFalse(probe(correct.replace('"xyz"', "false")))
        self.assertFalse(probe(correct.replace("uniqueId", "hideOnDesktop")))
        self.assertFalse(probe(correct.replace("uniqueId", "isDynamic")))
        self.assertFalse(probe(outer + content + 2 * end))
        self.assertFalse(probe(outer + content + content + end))
        self.assertFalse(probe(correct.replace(text, text + " 바뀐 문구")))
        self.assertFalse(probe(correct.replace("<p>", "<p hidden>")))
        self.assertFalse(
            probe(correct.replace("xyz", 'xyz"} --> <style>p{display:none}</style> <!-- {"a":"x'))
        )
        self.assertEqual(probe(correct), {"seoDescription": text})
        p["doc"]["blocks"][0]["html"] = ""
        self.assertFalse(probe(correct))

    def test_correct_only_verified_downscaled_dimensions(self):
        from share_images import header_size, intrinsic

        p, h, now, images = sample()
        candidate = projection(p, h, now, images)["picture"]
        real = intrinsic(candidate, [[7, "large", 1200, 900]])
        self.assertEqual((real["width"], real["height"]), (1200, 900))
        self.assertEqual(real["display"], [1024, 768])
        self.assertEqual(intrinsic(candidate, [[7, "large", 1024, 768]]), candidate)
        for owners in [
            [[7, "large", 1200, 901]],
            [[8, "large", 1200, 900]],
            [[7, "original", 1200, 900]],
            [],
        ]:
            with self.assertRaises(TransferError):
                intrinsic(candidate, owners)
        import struct

        self.assertEqual(
            header_size(b"GIF89a" + struct.pack("<HH", 1200, 900), "image/gif"), (1200, 900)
        )
        png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 1200, 900)
        self.assertEqual(header_size(png, "image/png"), (1200, 900))
        for body, mime in [(png, "image/gif"), (b"GIF8", "image/gif"), (png[:17], "image/png")]:
            with self.assertRaises(TransferError):
                header_size(body, mime)

    def test_templates_do_not_count_as_written_descriptions(self):
        for value in ("", "%excerpt%", " %excerpt% \n %excerpt% "):
            self.assertFalse(material(value))
        self.assertTrue(material("전기차 20% 할인"))


if __name__ == "__main__":
    unittest.main()
