"""Compare the anonymous WordPress head inventory with a frozen Rust render.

Read only sanitized metadata in the private archive. Never run source scripts.
The optional projection belongs to the original publication. The input snapshots,
saved editor history, original blocks and outbound event history are untouched.
"""

import argparse
import gzip
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import unquote

from catalog import MOUNT, CatalogError, encode_route
from ingest import apply
from line_breaks import cases as break_cases
from publication import ARCHIVE, ORIGIN, digest, media_rows, posts, require
from share_images import resolve_images, verify_images
from target import Target, TransferError

FIELDS = (
    "title",
    "description",
    "og:title",
    "twitter:title",
    "og:description",
    "twitter:description",
    "canonical",
    "og:url",
    "shortlink",
    "amphtml",
    "robots",
    "article:published_time",
    "article:modified_time",
    "og:image",
    "twitter:image",
    "og:image:width",
    "og:image:height",
)
TEMPLATE = re.compile(r"(?:%excerpt%\s*)+", re.I)
UNSAFE = re.compile(
    r"[<>\x00-\x1f\x7f]|%[a-z_]+%|AI로\s*자동\s*요약|ai-(?:faq|quiz|summary)|\[aifaq_", re.I
)
INDEX = {"follow", "index", "max-snippet:-1", "max-video-preview:-1", "max-image-preview:large"}


def material(value):
    text = value.strip()
    return bool(text and not TEMPLATE.fullmatch(text))


class Text(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.parts = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append(" ")

    def handle_data(self, value):
        self.parts.append(value)


def compact(text):
    return "".join(unicodedata.normalize("NFC", text).split())


def retained(value, blocks):
    # A description can be a shortened paragraph. Never keep a number,
    # punctuation or word that isn't in the surviving text.
    if not 12 <= len(value) <= 1000 or UNSAFE.search(value) or not compact(value):
        return False

    def normalize(text):
        return " ".join(unicodedata.normalize("NFC", text).split())

    needle = normalize(value)
    for b in blocks:
        if b.get("kind") != "paragraph":
            continue
        source = normalize("".join(Text(b.get("html", "")).parts))
        if source == needle or (len(needle) >= 120 and source.startswith(needle + " ")):
            return True
    return False


def nested_paragraph(value, post):
    """Admit a locked block only with the entire plain paragraph and source evidence."""
    blocks = post["doc"]["blocks"]
    raw = post.get("source", [])
    if not 12 <= len(value) <= 1000 or UNSAFE.search(value) or len(blocks) != len(raw):
        return False
    start = re.compile(r"<!-- wp:generateblocks/container (\{[^<>\r\n]{0,512}\}) -->")
    end = "<!-- /wp:generateblocks/container -->"
    paragraph = f"<!-- wp:paragraph -->\n<p>{value}</p>\n<!-- /wp:paragraph -->"
    for index, (block, source) in enumerate(zip(blocks, raw, strict=True)):
        if block.get("kind") != "legacy" or block.get("html") != value:
            continue
        if block.get("sourceKey") != digest(f"{post['id']}/{index}/{source}"):
            continue
        if digest("".join(raw)) != post.get("hash"):
            continue
        lines = source.strip().splitlines()
        count = (len(lines) - 3) // 2
        if (
            not 1 <= count <= 8
            or lines[count:-count] != paragraph.splitlines()
            or lines[-count:] != [end] * count
        ):
            continue
        for opening in lines[:count]:
            match = start.fullmatch(opening)
            if not match:
                break
            try:
                options = json.loads(match[1])
            except ValueError:
                break
            if (
                options.keys() - {"uniqueId", "isDynamic", "blockVersion"}
                or not isinstance(options.get("uniqueId", "_"), str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", options.get("uniqueId", "_"))
                or type(options.get("isDynamic", True)) is not bool
                or type(options.get("blockVersion", 1)) is not int
            ):
                break
        else:
            return True
    return False


def identity(post, h):
    path = ORIGIN + post["path"]
    require(h.get("canonical") == h.get("og:url") == path, "Different canonical")
    require(h.get("shortlink") == ORIGIN + "/?p=" + str(post["id"]), "Different article number")
    require(h.get("amphtml") in (None, path + "?amp=1"), "Different AMP link")
    require({k.strip() for k in h.get("robots", "").split(",")} == INDEX, "Check indexing directives")
    published = datetime.fromisoformat(post["published"])
    changed = max(published, datetime.fromisoformat(post["modified"]))
    require(datetime.fromisoformat(h["article:published_time"]) == published, "Publication has changed")
    if h.get("article:modified_time"):
        require(
            datetime.fromisoformat(h["article:modified_time"]) == changed, "Modification has changed"
        )
    for name in ("title", "description"):
        require(
            h.get(name) and h[name] == h.get("og:" + name) == h.get("twitter:" + name),
            "Public page and network metadata disagree",
        )
    require(h.get("og:image") and h["og:image"] == h.get("twitter:image"), "Inconsistent sharing image")


def picture(h, photo, featured):
    url = h["og:image"]
    if not photo:
        require(
            not featured
            and url == ORIGIN + MOUNT + "2023/10/이콘밍글-설명.jpg"
            and (int(h["og:image:width"]), int(h["og:image:height"])) == (1200, 630),
            "Unknown publication fallback",
        )
        return None
    require(url.startswith(ORIGIN + MOUNT), "Outside the public upload path")
    path = url[len(ORIGIN) :]
    name = unquote(path[len(MOUNT) :], errors="strict")
    try:
        key, wire = encode_route(name)
    except (ValueError, CatalogError) as exc:
        raise TransferError("Unsafe media name") from exc
    require(
        path in (wire, MOUNT + name) and not re.search(r"""[\s<>"'?#\\]""", path), "Unsafe media path"
    )
    w, hgt = int(h["og:image:width"]), int(h["og:image:height"])
    require(0 < w <= 65535 and 0 < hgt <= 65535, "Invalid image size")
    if wire == photo["path"]:
        require((w, hgt) == (photo["width"], photo["height"]), "Image size drift")
        if path == wire:
            return None
    return {
        "key": key.hex(),
        "path": path,
        "wire": wire,
        "width": w,
        "height": hgt,
        "featured": featured,
    }


def projection(post, head, current, images, *, line_break=None):
    doc = post["doc"]
    h = {name: head.get(name) for name in FIELDS}
    identity(post, h)
    defaults = {}
    title = h["title"]
    if current["title"] != title:
        require(
            len(title) <= 300
            and not UNSAFE.search(title)
            and (
                compact(title) == compact(current["title"]) or title == current["title"] + " - 이콘밍글"
            ),
            "Incompatible search title",
        )
        defaults["seoTitle"] = title
    text = h["description"]
    review = False
    if post["searchReview"]:
        require(text != current["description"], "Retired description reappeared")
    elif line_break is not None and text != current["description"]:
        require(
            line_break == (text, current["description"])
            and not doc["seoDescription"]
            and not doc["excerpt"],
            "Inconsistent automatic line break",
        )
        # No manual value is written. Both complete renderings are tied to
        # the same first paragraph, block digest and absence of editorial text.
    elif text != current["description"]:
        if material(doc.get("seoDescription", "")) or doc.get("excerpt", "").strip():
            # Never replace deliberately entered wording with the output of
            # a filter which might have interpreted percent signs as tokens.
            review = compact(text) != compact(current["description"])
        elif retained(text, doc["blocks"]) or nested_paragraph(text, post):
            defaults["seoDescription"] = text
        else:
            review = True
    proof = sha256(json.dumps(h, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    featured = doc.get("featured")
    return {
        "article": post["id"],
        "source": post["hash"],
        "proof": proof,
        "path": post["path"],
        "defaults": defaults,
        "review": review,
        "picture": picture(h, images.get(featured), featured),
    }


def inventory():
    result = {}
    for filename in ("guest-meta.jsonl", "public-guest-meta.jsonl"):
        with (ARCHIVE / filename).open("rb") as src:
            for data in src:
                ident, _, record = json.loads(data)
                if record is None:
                    continue
                require(type(ident) is int and isinstance(record, dict), "Unrecognized metadata")
                if ident in result:
                    require(
                        all(result[ident].get(k) == record.get(k) for k in FIELDS),
                        "Cached and public evidence disagree",
                    )
                result[ident] = record
    return result


class Rendered(Text):
    def __init__(self, source):
        self.heading = False
        self.description = None
        super().__init__(source.partition("</head>")[0])

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.heading = True
        if tag == "meta" and dict(attrs).get("name") == "description":
            require(self.description is None, "Multiple search descriptions")
            self.description = dict(attrs)["content"]

    def handle_endtag(self, tag):
        if tag == "title":
            self.heading = False

    def handle_data(self, text):
        if self.heading:
            self.parts.append(text)


def compare(rendered=None):
    previous = inventory()
    breaks = break_cases(previous)
    images = media_rows()
    counts = Counter()
    rows = []
    with gzip.open(rendered or ARCHIVE / "focused-heads.jsonl.gz") as stream:
        for post in posts():
            ident = post["id"]
            html, amp = (json.loads(next(stream)) for _ in range(2))
            require(
                ident == html["id"] == amp["id"] and html["amp"] is False and amp["amp"] is True,
                "Mismatched render order",
            )
            h = previous.pop(ident, None)
            if h is None:
                counts["missing"] += 1
                continue
            output = Rendered(html["html"])
            current = {"title": "".join(output.parts), "description": output.description}
            require(current["description"] and current["title"], "Missing current metadata")
            try:
                change = projection(post, h, current, images, line_break=breaks.get(ident))
            except (ValueError, KeyError, TypeError, TransferError) as exc:
                raise TransferError(f"Cannot reconcile article {ident} ({type(exc).__name__})") from exc
            counts["compared"] += 1
            if ident in breaks and current["description"] == breaks[ident][1]:
                counts["lineBreaks"] += 1
            counts["missingAmpLink"] += int(not h.get("amphtml"))
            counts["title"] += int("seoTitle" in change["defaults"])
            counts["description"] += int("seoDescription" in change["defaults"])
            counts["review"] += int(change["review"])
            counts["priorReview"] += int(post["searchReview"])
            counts["picture"] += int(change["picture"] is not None)
            if change["picture"] or change["defaults"] or change["review"]:
                rows.append(change)
        require(next(stream, None) is None and not previous, "Unexpected archive entries")
    counts["intrinsicSize"] = resolve_images(rows)
    return counts, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["vultr", "disposable"])
    args = parser.parse_args()
    os.umask(0o077)
    stats, rows = compare()
    print(dict(stats))
    require(not stats["missing"] and rows, "Incomplete evidence. Nothing registered.")
    data = b"".join(
        (json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode() for row in rows
    )
    print(len(rows), "originals with additional metadata", sha256(data).hexdigest()[:16])
    if args.target:
        target = Target(args.target)
        dst = ARCHIVE / ("search-reference-" + args.target + ".jsonl")
        require(
            not dst.is_symlink() and (not dst.exists() or data == dst.read_bytes()),
            "Review earlier evidence",
        )
        verify_images(target, rows)
        added = apply(target, "search_reference.sql", rows)
        require(
            target.sql("SELECT count(*) FROM wp_search_reference;") == str(len(rows)),
            "Review target evidence",
        )
        if not dst.exists():
            with dst.open("xb") as f:
                f.write(data)
        print(added, "new search records. No editorial revision written.")


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
