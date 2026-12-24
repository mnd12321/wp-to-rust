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
            block("image", variant="/x.jpg", caption="그림 & 사진", credit="편집부"),
            block("legacy", html="<ul><li>항목 1</li><li>항목 2</li></ul>"),
        )
        self.parts = [
            "<h3>원문 &#38; 확인</h3>",
            "<p><strong>사진</strong><br>앞</p>",
            '<figure><picture><source><img src="/x.jpg" alt="대체"></picture><figcaption>그림 &amp; 사진 / 편집부</figcaption></figure>',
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
        images = {
            "pic": [
                {"type": "text", "body": "소개"},
                {"type": "photo", "original": "https://example.org/x", "caption": "원본 설명"},
            ]
        }
        expected = expected_body(
            post,
            images,
            {
                "movie": {
                    "link": "https://www.youtube.com/embed/Abc2345_TsM",
                    "caption": "영상",
                    "poster": "/p.jpg",
                }
            },
        )
        photos = '<p>소개</p><figure class="preserved-photo"><a href="https://example.org/x">비공개 링크</a><figcaption>원본 설명</figcaption></figure>'
        video = (
            '<figure class="clip"><amp-img src="/p.jpg"></amp-img><figcaption>영상</figcaption></figure>'
        )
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


class BodyMeaning(unittest.TestCase):
    def test_identical_text_does_not_excuse_a_lost_correction_or_quote(self):
        for part in ("del", "ins", "strong", "sup", "blockquote", "ol"):
            body = f"<{part}>수정</{part}> 내용"
            expected = proof(block("legacy", html=body))
            compare_body(expected, '<div class="legacy">' + body + "</div>")
            for variant in ("수정 내용", f"<{part}>수정 내용</{part}>"):
                with self.assertRaises(AssertionError):
                    compare_body(expected, '<div class="legacy">' + variant + "</div>")

    def test_table_cells_and_spans(self):
        start = '<table><tbody><tr><td colspan="2">가'
        end = "</td></tr></tbody></table>"
        expected = proof(block("legacy", html=start + "</td><td>나" + end))
        for inner in [start + "나" + end, start.replace("2", "3") + "</td><td>나" + end]:
            with self.assertRaises(AssertionError):
                compare_body(expected, '<div class="legacy">' + inner + "</div>")

    def test_hyperlink_target_and_word_range(self):
        original = '<a href="https://example.org/a?r=1&amp;tab=2">A</a>B'
        expected = proof(block("paragraph", html=original))
        compare_body(expected, "<p>" + original + "</p>")
        for changed in [original.replace("/a?", "/b?"), original.replace("A</a>B", "</a>AB"), "AB"]:
            with self.assertRaises(AssertionError):
                compare_body(expected, "<p>" + changed + "</p>")
        internal = proof(block("paragraph", html='<a href="https://econmingle.com/story/">글</a>'))
        compare_body(internal, '<p><a href="/story/" rel="noopener noreferrer">글</a></p>')
        with self.assertRaises(AssertionError):
            compare_body(internal, '<p><a href="//story/">글</a></p>')

    def test_toolbar_loses_action_only(self):
        source = (
            '<a href="https://econmingle.com/wp-admin/admin-post.php?action=clear-breeze-cache">글</a>'
        )
        expected = proof(block("paragraph", html=source))
        compare_body(expected, '<p><a rel="noreferrer noopener">글</a></p>')
        with self.assertRaises(AssertionError):
            compare_body(expected, "<p>" + source + "</p>")

    def test_caption_keeps_its_image(self):
        expected = proof(
            block("image", variant="/1.png", caption="가"),
            block("image", variant="/2.png", caption="나"),
        )
        first = '<figure><img src="/1.png"><figcaption>가</figcaption></figure>'
        second = '<figure><amp-img src="/2.png"></amp-img><figcaption>나</figcaption></figure>'
        compare_body(expected, first + second)
        for changed in [
            first.replace("1.png", "2.png") + second.replace("2.png", "1.png"),
            first.replace("가", "나") + second.replace("나", "가"),
            second + first,
        ]:
            with self.assertRaises(AssertionError):
                compare_body(expected, changed)

    def test_archived_caption_link_and_emphasis_keep_the_correct_range(self):
        for raw in [
            "앞<br>뒤",
            "앞<strong>뒤</strong>",
            '<a href="https://example.org/@source">앞</a>뒤',
        ]:
            doc = {
                "doc": {"blocks": [block("image", variant="/a.jpg", caption="앞뒤")]},
                "source": [
                    f'<figure><img src="https://econmingle.com/a.jpg"><figcaption class="old">{raw}</figcaption></figure>'
                ],
            }
            expected = expected_body(doc, {}, {})
            prefix = '<figure><img src="/a.jpg"><figcaption>'
            compare_body(expected, prefix + raw + "</figcaption></figure>")
            with self.assertRaises(AssertionError):
                compare_body(expected, prefix + "앞뒤</figcaption></figure>")

    def test_literal_angle_brackets_in_credit_are_text(self):
        doc = {
            "doc": {"blocks": [block("image", variant="/a.jpg", caption="1 < 2 > 0")]},
            "source": ['<figure><img src="/a.jpg"><figcaption>1 < 2 > 0</figcaption></figure>'],
        }
        expected = expected_body(doc, {}, {})
        compare_body(
            expected, '<figure><img src="/a.jpg"><figcaption>1 &lt; 2 &gt; 0</figcaption></figure>'
        )

    def test_disabled_legacy_link_loses_only_its_target(self):
        expected = proof(block("paragraph", html='<a href="javascript:;">링크</a>'))
        compare_body(expected, "<p><a>링크</a></p>")
        with self.assertRaises(AssertionError):
            compare_body(expected, '<p><a href="javascript:;">링크</a></p>')
        with self.assertRaises(AssertionError):
            compare_body(expected, "<p></p>")

    def test_video_identity_and_private_poster(self):
        doc = {"doc": {"blocks": [block("legacy", sourceKey="m")]}}
        info = {
            "link": "https://www.youtube.com/embed/Abc2345_TsM",
            "caption": "영상",
            "poster": "/p.jpg",
        }
        expected = expected_body(doc, {}, {"m": info}, release=True)
        private = expected_body(doc, {}, {"m": info})
        public = (
            '<figure class="clip"><iframe src="'
            + info["link"]
            + '"></iframe><figcaption>영상</figcaption></figure>'
        )
        amp = '<figure class="clip"><amp-youtube data-videoid="Abc2345_TsM"></amp-youtube><figcaption>영상</figcaption></figure>'
        poster = '<figure class="clip"><img src="/p.jpg"><span>비공개</span><figcaption>영상</figcaption></figure>'
        compare_body(expected, public)
        compare_body(expected, amp)
        compare_body(private, poster)
        for want, changed in [
            (expected, amp.replace("Abc", "Abd")),
            (expected, poster),
            (private, public),
            (private, poster.replace("p.jpg", "p2.jpg")),
        ]:
            with self.assertRaises(AssertionError):
                compare_body(want, changed)


if __name__ == "__main__":
    unittest.main()
