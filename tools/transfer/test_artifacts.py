import unittest

from artifacts import record, validate
from target import TransferError

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><path d="M0 0L2 2" fill="white"/></svg>'


class Originals(unittest.TestCase):
    def test_historical_only(self):
        validate(SVG)
        self.assertEqual(record("2022/01/missing.png", b"", [])["mime"], "image/png")
        self.assertEqual(record("2022/01/simple.svg", SVG, [])["mime"], "image/svg+xml")
        for name, body in [("other.png", SVG), ("empty.svg", b""), ("file.jpg", b"")]:
            with self.assertRaises(TransferError):
                record("2022/01/" + name, body, [])

    def test_not_general_svg_support(self):
        for body in [
            SVG.replace(b"path", b"script"),
            SVG.replace(b"path", b"foreignObject"),
            SVG.replace(b"white", b"url(https://example.org/a)"),
            SVG.replace(b"viewBox", b"onload"),
            SVG.replace(b"<path", b'<path href="#"'),
            b'<?xml-stylesheet href="style.css"?>' + SVG,
            b'<!DOCTYPE svg SYSTEM "file">' + SVG,
            b'<!DOCTYPE svg [<!ENTITY x "value">]>' + SVG,
            SVG.replace(b"<path", b"<?test unsafe?><path"),
            SVG.replace(b"<path", b'<path clip-path="url(#unknown)"'),
            SVG.replace(b"<path", b'<g xmlns="http://www.w3.org/1999/xhtml"/><path'),
        ]:
            with self.assertRaises(TransferError):
                validate(body)
