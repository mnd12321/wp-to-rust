import unittest

from lab_cases import choose
from landing_urls import ORIGIN, as_path


class ReaderSample(unittest.TestCase):
    def setUp(self):
        self.rows = {f"/car/test-{i}/": (i, i, i, -i) for i in range(1, 11)}
        self.views = [
            ("/car/test-1/", 1),
            ("/car/test-1/", 40),
            ("/car/test-2/", 39),
            ("/car/test-3/", 38),
            ("/car/test-4/", 37),
            ("/author/name/", 300),
        ]

    def test_distinct_cases_are_ordered_by_clicks_then_path(self):
        search = [self.views[0], self.views[2], (self.views[2][0], 1), self.views[1], *self.views[3:]]
        found = choose(self.rows, search, self.views)
        self.assertEqual(found["search"], ["/car/test-1/", "/car/test-2/"])
        self.assertEqual(found["discover"], ["/car/test-3/", "/car/test-4/"])
        self.assertEqual(
            found["stress"], ["/car/test-10/", "/car/test-9/", "/car/test-8/", "/car/test-5/"]
        )

    def test_only_public_landing_paths(self):
        for amp in ["", "?amp=1"]:
            self.assertEqual(as_path(ORIGIN + "/car/차/" + amp), ("/car/%EC%B0%A8/", amp[1:]))
        for bad in [
            "//x/",
            "/car/old/?visit=private",
            "/a/#bad",
            "/a/\n",
            "/a/%0A",
            "/a/%2f",
            "/a/%GG",
            "/a/\\",
            "/a/../",
            "/a/%2e/",
            "/a/%FF",
        ]:
            with self.assertRaises(ValueError):
                as_path(ORIGIN + bad)
        with self.assertRaises(ValueError):
            as_path(ORIGIN + ".invalid/car/a/")

    def test_never_reuse_a_case_or_pad_missing_data(self):
        for bad in [
            [],
            self.views[:2],
            [("/car/test-1/", -1), *self.views],
            [("/car/test-1/", 0.5), *self.views],
        ]:
            with self.assertRaises(ValueError):
                choose(self.rows, self.views, bad)
        with self.assertRaises(ValueError):
            choose(dict(list(self.rows.items())[:7]), self.views, self.views)
