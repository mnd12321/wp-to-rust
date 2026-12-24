import unittest

from verify_coverage import safe, verify


class Coverage(unittest.TestCase):
    def test_no_authority_or_opaque_query(self):
        for path in (
            "https://other.test/",
            "//other.test/",
            "/%2fother.test",
            "/?q=a",
            "/admin?token",
            "/x/%3f",
            "/x/../",
            "/x%00",
            "/x%23",
            "/path?amp=1&extra=1",
        ):
            self.assertFalse(safe(path))
        self.assertTrue(safe("/article/old/?amp=1"))

    def test_redirect_requires_exact_live_canonical(self):
        row = [dict(kind="redirect", path="/old/")]
        expected = [dict(status=301, source="/old/", target="/new/")]
        data = {
            "/old/": (301, "/new/", b""),
            "/new/": (200, "", b'<link rel="canonical" href="https://econmingle.com/new/">'),
        }
        verify(row, expected, data.get)
        for path, response in [
            ("/old/", (301, "/other/", b"")),
            ("/new/", (301, "/again/", b"")),
            ("/new/", (200, "", b"")),
        ]:
            with self.assertRaises(AssertionError):
                verify(row, expected, {**data, path: response}.get)
