"""Compare ordered text and captions in all four renderings of the frozen imports.

Never log article content. Keep compact digests so the release check can discard
the original paragraphs before it starts streaming HTML.
"""

import json
import re
import sys
from contextlib import redirect_stdout
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import quote, unquote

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
    movies = {v["token"]: v["info"] for v in clips}
    assert len(keys) == len(records) == len(pictures) == 130 and len(movies) == len(clips) == 3
    assert pictures.keys().isdisjoint(movies)
    return pictures, movies


def stamp(kind, text, *media):
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return kind, sha256(json.dumps([normalized, *media], ensure_ascii=False).encode()).digest()


ORIGIN = "https://econmingle.com"
EMBED = "https://www.youtube.com/embed/"
SEMANTIC = (
    set(
        "a b i s del ins em strong sup sub u mark code br p ul ol li blockquote cite figure figcaption table caption thead tbody tfoot tr td th".split()
    )
    | HEADINGS
)
ATTRS = {
    "td": ("colspan", "rowspan"),
    "th": ("colspan", "rowspan", "scope"),
    "ol": ("start", "reversed", "type"),
    "li": ("value",),
}


def address(url):
    if url and url.startswith(ORIGIN + "/"):
        return url[len(ORIGIN) :]
    return url


def marker(tag, pairs, *, source=False):
    # Encoded boundaries preserve a link's target AND which words it covers.
    if tag.removeprefix("/") not in SEMANTIC:
        return ""
    fields = []
    if tag == "a":
        href = dict(pairs).get("href")
        if source and href == "javascript:;":
            href = None
        if (
            source
            and href
            and any(
                k in unquote(href).lower()
                for k in ("/wp-admin/", "_wpnonce=", "action=clear-breeze-cache")
            )
        ):
            href = None
        fields = [address(href)]
    elif tag in ATTRS:
        fields = [dict(pairs).get(k) for k in ATTRS[tag]]
    return "\0" + json.dumps([tag, *fields]) + "\0"


class Inline(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.words = []

    def handle_data(self, data):
        assert "\0" not in data
        self.parts.append(data)
        self.words.append(data)

    def handle_starttag(self, tag, pairs):
        self.parts.append(marker(tag, pairs, source=True))

    def handle_endtag(self, tag):
        if tag not in VOID:
            self.parts.append(marker("/" + tag, ()))


def inline(raw):
    assert "\0" not in raw
    if "<" not in raw and "&" not in raw:
        return raw
    parser = Inline()
    parser.feed(raw)
    parser.close()
    return "".join(parser.parts)


def expected_body(post, pictures, movies, *, release=False):
    result = []
    blocks = post["doc"]["blocks"]
    if "id" in post:
        assert len(post["source"]) == len(blocks)
    for i, b in enumerate(blocks):
        kind, key, raw = b["kind"], b.get("sourceKey"), b.get("html", "")
        if kind == "paragraph":
            if key and raw.strip(" \n\t\r") in OLD_ADS:
                continue
            result.append(stamp("p", inline(raw)))
        elif kind == "heading":
            result.append(stamp("h" + str(b["level"]), inline(raw)))
        elif kind == "image":
            note = [b.get(k, "").strip() for k in ("caption", "credit")]
            if "source" in post:
                # The stored editor caption is intentionally plain. Inspect the original
                # figure independently to notice a missing credit link or line break.
                values = re.findall(r"<figcaption\b[^>]*>(.*?)</figcaption>", post["source"][i], re.S)
                assert len(values) <= 1
                value = values[0].strip() if values else ""
                parser = Inline()
                parser.feed(value)
                parser.close()
                assert "".join(parser.words).strip() == note[0]
                note[0] = "".join(parser.parts)
            result.append(stamp("image", " / ".join(filter(None, note)), b["variant"]))
        elif kind == "legacy":
            if key in movies:
                v = movies[key]
                if v["link"].startswith(EMBED):
                    media = [v["link"] if release else v["poster"]]
                else:
                    media = [v["poster"], address(v["link"])]
                result.append(stamp("clip", v["caption"], *media))
            elif key in pictures:
                for part in pictures[key]:
                    if part["type"] == "text":
                        result.append(stamp("p", part["body"]))
                    else:
                        assert part["type"] == "photo"
                        src = address(part["original"])
                        if src.startswith("/"):
                            src = quote(src, safe="/%")
                        result.append(stamp("preserved-photo", part["caption"], src))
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

    def start_block(self, tag, attrs):
        self.parts = []
        self.media = []
        if tag == "div":
            self.kind = attrs.get("class")
            assert self.kind in {"legacy", "ad-slot", "amp-slot"}
        elif tag == "figure":
            self.kind = attrs.get("class", "image")
            assert self.kind in {"image", "preserved-photo", "clip"}
        else:
            assert tag == "p" or tag in HEADINGS
            self.kind = tag

    def figure_element(self, tag, attrs):
        if tag in {"img", "amp-img", "iframe"}:
            self.media.append(attrs["src"])
        elif tag == "a" and self.kind == "preserved-photo":
            self.media.append(attrs["href"])
        elif self.kind == "clip":
            if tag in {"video", "amp-video"}:
                self.media.append(attrs["poster"])
            elif tag == "source":
                self.media.append(attrs["src"])
            elif tag == "amp-youtube":
                self.media.append(EMBED + attrs["data-videoid"])

    def handle_starttag(self, tag, pairs):
        if not self.stack:
            self.start_block(tag, dict(pairs))
        elif "figcaption" in self.stack:
            self.parts.append(marker(tag, pairs))
        elif self.stack[0] == "figure":
            self.figure_element(tag, dict(pairs))
        elif self.kind not in ("ad-slot", "amp-slot"):
            self.parts.append(marker(tag, pairs))
        if tag not in VOID:
            self.stack.append(tag)

    def handle_data(self, data):
        assert "\0" not in data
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
        if self.kind in ("ad-slot", "amp-slot"):
            return
        if not self.stack:
            self.result.append(stamp(self.kind, "".join(self.parts), *self.media))
        elif self.stack[0] != "figure" or "figcaption" in self.stack:
            self.parts.append(marker("/" + tag, ()))


def compare_body(expected, body):
    parser = Rendered()
    parser.feed(body)
    parser.close()
    assert not parser.stack
    assert len(parser.result) == len(expected), "Article block count changed"
    for number, (a, b) in enumerate(zip(expected, parser.result, strict=True), 1):
        if a != b:
            raise AssertionError(f"Article block {number} changed ({a[0]} to {b[0]})")
