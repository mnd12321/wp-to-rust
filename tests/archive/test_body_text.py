"""The text comparison must notice lost prose even when the SEO head still matches."""

import unittest

from body_text import compare_body, expected_body


def block(kind, **kw):
    return {"kind": kind, "sourceKey": "archived", **kw}


def proof(*blocks):
    return expected_body({"doc": {"blocks": blocks}}, {}, {})


class ArticleBody(unittest.TestCase):
    def setUp(self):
        self.expected = proof(
            block("heading", level=3, html="원문 &amp; 확인"),
            block("paragraph", html="<strong>사진</strong><br/>앞"),
            block("image", caption="그림 & 사진", credit="편집부"),
            block("legacy", html="<ul><li>항목 1</li><li>항목 2</li></ul>"),
        )
        self.parts = [
            "<h3>원문 &#38; 확인</h3>",
            "<p>사진<br>앞</p>",
            '<figure><picture><source><img alt="대체"></picture><figcaption>그림 &amp; 사진 / 편집부</figcaption></figure>',
            '<div class="legacy"><ul><li>항목 1</li><li>항목 2</li></ul></div>',
        ]

    def test_comparison_and_rejections(self):
        h, p, photo, legacy = self.parts
        compare_body(self.expected, "".join(self.parts))
        compare_body(
            self.expected,
            h + p + '<div class="ad-slot"><ins></ins><script>void 0</script></div>' + photo + legacy,
        )
        compare_body(
            self.expected, h + p + '<div class="amp-slot"><amp-ad></amp-ad></div>' + photo + legacy
        )
        for changed in [
            p + photo + legacy,
            h + p + p + photo + legacy,
            p + h + photo + legacy,
            h.replace("h3", "h2") + p + photo + legacy,
            h + p.replace("<br>", " ") + photo + legacy,
            h + p + photo.replace("편집부", "기자") + legacy,
            h + p + photo + legacy.replace("항목 2", "항목 3"),
            h + p + photo + legacy + "extra",
            h + p + photo + legacy + "<script>unexpected()</script>",
            h + p + photo + legacy + "<p>",
        ]:
            with self.assertRaises(AssertionError):
                compare_body(self.expected, changed)

    def test_markers_are_scoped(self):
        retired = '[with_ad type="2"]'
        expected = proof(
            block("paragraph", html=retired),
            {"kind": "paragraph", "html": retired},
            block("paragraph", html="예시 " + retired),
            block("paragraph", html="[NBS]"),
        )
        visible = f"<p>{retired}</p><p>예시 {retired}</p><p>[NBS]</p>"
        compare_body(expected, visible)
        with self.assertRaises(AssertionError):
            compare_body(expected, visible.replace(retired, ""))

    def test_preserved_layout_and_video(self):
        post = {
            "doc": {"blocks": [block("legacy", sourceKey="pic"), block("legacy", sourceKey="movie")]},
            "source": ["original", "video"],
        }
        images = {"pic": [{"type": "text", "body": "소개"}, {"type": "photo", "caption": "원본 설명"}]}
        expected = expected_body(post, images, {"movie": "영상"})
        photos = '<p>소개</p><figure class="preserved-photo"><a>비공개 링크</a><figcaption>원본 설명</figcaption></figure>'
        video = '<figure class="clip"><amp-youtube></amp-youtube><figcaption>영상</figcaption></figure>'
        compare_body(expected, photos + video)
        with self.assertRaises(AssertionError):
            compare_body(expected, video + photos)

    def test_entity_and_whitespace(self):
        expected = proof(block("paragraph", html="1&nbsp;2 &lt;br&gt; 3"))
        compare_body(expected, "<p>1\u00a02 &lt;br&gt; 3</p>")
        for html in ["<p>1 2 &lt;br&gt; 3</p>", "<p>1&nbsp;2 <br> 3</p>"]:
            with self.assertRaises(AssertionError):
                compare_body(expected, html)

    def test_empty_legacy_block_and_paragraph_are_different(self):
        expected = proof(block("legacy", html=""), block("paragraph", html=""))
        compare_body(expected, "<p></p>")
        with self.assertRaises(AssertionError):
            compare_body(expected, "")


if __name__ == "__main__":
    unittest.main()
