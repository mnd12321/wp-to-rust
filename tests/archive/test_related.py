import unittest

from related import check, recommendations


def entry(i, tags, section="world", day=1):
    return dict(
        id=i,
        doc=dict(tags=tags, category=section),
        path=f"/story/{i}/",
        published=f"2026-01-{day:02d}T01:02:03Z",
    )


class Related(unittest.TestCase):
    def test_tag_section_latest_then_time_and_id(self):
        data = [
            entry(1, ["한국", "EV"]),
            entry(2, ["ev"], "car"),
            entry(3, ["한국", "ev"]),
            entry(4, [], day=2),
            entry(5, [], "car"),
            entry(6, [], "car", 3),
            entry(7, [], "car", 3),
        ]
        self.assertEqual([i for i, path in recommendations(iter(data))[1]], [3, 2, 4, 7, 6])
        self.assertEqual([i for i, path in recommendations(data)[5]], [7, 6, 2, 4, 3])
        self.assertEqual(recommendations(data[:1]), {1: []})

    def test_ties_and_self_in_top_five(self):
        items = [entry(n, ["same"]) for n in range(1, 10)]
        self.assertEqual([i for i, _ in recommendations(items)[8]], [9, 7, 6, 5, 4])

    def test_article_number_and_url_must_both_match(self):
        region = '<aside data-related="true"><a class="card rail" href="/story/2/" data-story="2">link</a></aside>'
        expected = [(2, "/story/2/")]
        check(region, expected)
        for bad in [
            region + region,
            region.replace("/2/", "/3/"),
            region.replace('"2"', '"3"'),
            region.replace("rail", "lead"),
        ]:
            with self.assertRaises(AssertionError):
                check(bad, expected)
