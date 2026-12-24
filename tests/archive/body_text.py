"""Compare ordered text and captions in all four renderings of the frozen imports.

Never log article content. Keep compact digests so the release check can discard
the original paragraphs before it starts streaming HTML.
"""

import sys
from contextlib import redirect_stdout
from hashlib import sha256
from html.parser import HTMLParser

VOID = {"img", "source", "br", "hr", "wbr", "track"}
HEADINGS = {f"h{n}" for n in range(1, 7)}
OLD_ADS = {'[with_ad type="1"]', '[with_ad type="2"]'}


def source_layouts():
    """Resolve exceptional galleries and clips from the original archived blocks only."""
    from figures import SKIP, Figure
    from publication import posts
    from review import manifest
    from videos import extract

    with redirect_stdout(sys.stderr):
        records = [r for r in manifest() if r["reason"] not in SKIP]
        clips = extract()[0]["videos"]
    keys = {r["token"] for r in records}
    pictures = {}
    for post in posts():
        if not post["hold"]:
            continue
        for block, raw in zip(post["doc"]["blocks"], post["source"], strict=True):
            key = block["sourceKey"]
            if key in keys:
                assert key not in pictures
                pictures[key] = Figure().read(raw)
    movies = {v["token"]: v["info"]["caption"] for v in clips}
    assert len(keys) == len(records) == len(pictures) == 130 and len(movies) == len(clips) == 3
    assert pictures.keys().isdisjoint(movies)
    return pictures, movies


def stamp(kind, text):
    return kind, sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode()).digest()


class Inline(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, pairs):
        if tag == "br":
            self.parts.append("\0")


def inline(raw):
    if "<" not in raw and "&" not in raw:
        return raw
    parser = Inline()
    parser.feed(raw)
    parser.close()
    return "".join(parser.parts)


def expected_body(post, pictures, movies):
    result = []
    for b in post["doc"]["blocks"]:
        kind, key, raw = b["kind"], b.get("sourceKey"), b.get("html", "")
        if kind == "paragraph":
            if key and raw.strip(" \n\t\r") in OLD_ADS:
                continue
            result.append(stamp("p", inline(raw)))
        elif kind == "heading":
            result.append(stamp("h" + str(b["level"]), inline(raw)))
        elif kind == "image":
            note = [b.get(k, "").strip() for k in ("caption", "credit")]
            result.append(stamp("image", " / ".join(filter(None, note))))
        elif kind == "legacy":
            if key in movies:
                result.append(stamp("clip", movies[key]))
            elif key in pictures:
                for part in pictures[key]:
                    if part["type"] == "text":
                        result.append(stamp("p", part["body"]))
                    else:
                        assert part["type"] == "photo"
                        result.append(stamp("preserved-photo", part["caption"]))
            elif raw.strip():
                result.append(stamp("legacy", inline(raw)))
        else:
            raise AssertionError("New block type in the frozen archive")
    return result


class Rendered(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.result = []

    def handle_starttag(self, tag, pairs):
        if not self.stack:
            attrs = dict(pairs)
            self.parts = []
            if tag == "div":
                self.kind = attrs.get("class")
                assert self.kind in {"legacy", "ad-slot", "amp-slot"}
            elif tag == "figure":
                self.kind = attrs.get("class", "image")
                assert self.kind in {"image", "preserved-photo", "clip"}
            else:
                assert tag == "p" or tag in HEADINGS
                self.kind = tag
        if tag == "br":
            self.handle_data("\0")
        if tag not in VOID:
            self.stack.append(tag)

    def handle_data(self, data):
        if not self.stack:
            assert not data.strip()
        elif self.stack[0] == "figure" and "figcaption" not in self.stack:
            # Private placeholders may contain a link or a disabled-player notice.
            if self.kind == "image":
                assert not data.strip()
        elif self.kind in ("ad-slot", "amp-slot"):
            assert not data.strip() or self.stack[-1] == "script"
        else:
            self.parts.append(data)

    def handle_endtag(self, tag):
        assert self.stack and self.stack[-1] == tag
        self.stack.pop()
        if not self.stack and self.kind not in ("ad-slot", "amp-slot"):
            self.result.append(stamp(self.kind, "".join(self.parts)))


def compare_body(expected, body):
    parser = Rendered()
    parser.feed(body)
    parser.close()
    assert not parser.stack
    assert len(parser.result) == len(expected), "Article block count changed"
    for number, (a, b) in enumerate(zip(expected, parser.result, strict=True), 1):
        if a != b:
            raise AssertionError(f"Article block {number} changed ({a[0]} to {b[0]})")
