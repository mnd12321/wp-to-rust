import hashlib
import unittest

from line_breaks import candidate


def example(text):
    body = "<p>" + text + "</p>"
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
    post = dict(
        id=75,
        hash=sha(body),
        searchReview=False,
        source=[body],
        doc=dict(
            seoDescription="",
            excerpt="",
            blocks=[dict(kind="paragraph", html=text, sourceKey=sha("75/0/" + body))],
        ),
    )
    meta = dict(id=75, sha=post["hash"], meta={"rank_math_description": "%excerpt%"}, excerpt="")
    return post, meta


class SoftBreaks(unittest.TestCase):
    def test_match_both_versions_in_full(self):
        html = "<strong>출발</strong><br>다음 이야기<br>마무리"
        post, row = example(html)
        old = "출발다음 이야기마무리"
        self.assertEqual(candidate(post, row, old), "출발 다음 이야기 마무리")
        self.assertIsNone(candidate(post, row, old[:-1]))
        self.assertIsNone(candidate(post, row, old + " 뒤"))
        self.assertIsNone(candidate(post, row, old.replace(" ", "")))

    def test_keep_uncertain_boundaries_out(self):
        for s in (
            "10<br>% 절약",
            "12<br>34",
            "A<br>BC",
            "토지 <br>대금",
            "가" + "나" * 158 + "<br>다",
            "서울<br><br>속보",
            "가수&lt;br&gt;신곡",
            "가<br>2위",
            "냉장고<br>ℓ",
            "<i>첫째</i><br>마지막",
        ):
            self.assertIsNone(
                candidate(*example(s), s.replace("<br>", "").replace("<i>", "").replace("</i>", "")), s
            )

    def test_scope_and_evidence(self):
        for mutate in [
            lambda p, r: r.update(excerpt="수동 지정"),
            lambda p, r: r["meta"].update(rank_math_description="수동"),
            lambda p, r: p["doc"].update(seoDescription="수동"),
            lambda p, r: p.update(searchReview=True),
            lambda p, r: p["doc"]["blocks"][0].update(kind="heading"),
            lambda p, r: p["source"].clear(),
            lambda p, r: r.update(sha="0" * 64),
            lambda p, r: r.update(id=42),
        ]:
            p, r = example("첫째<br>둘째")
            mutate(p, r)
            self.assertIsNone(candidate(p, r, "첫째둘째"))
