"""Bind offline warnings to immutable original blocks. Never fetch external assets."""

import argparse
import json
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from ingest import apply
from publication import ARCHIVE, DELTA, posts, require
from target import Target, TransferError

LAYOUTS = {
    "core/video": "video",
    "core/gallery": "gallery",
    "core/embed": "embed",
    "generateblocks/container": "container",
    "generateblocks/image": "layout-image",
}
IMAGES = {"external", "known-404", "unmapped", "id-conflict"}


def resolve(article, warnings):
    blocks = list(zip(article["doc"]["blocks"], article["source"], strict=True))
    used = set()
    remaining = Counter(w["url"] for w in warnings if w["reason"] == "layout")
    for item in warnings:
        reason = item["reason"]
        raw = item["url"]
        if reason == "layout":
            require(raw in LAYOUTS, "Unknown layout")
            pattern = r"^\s*<!--\s+wp:" + re.escape(raw.removeprefix("core/")) + r"(?:\s|-->)"
            candidates = [
                i
                for i, (block, source) in enumerate(blocks)
                if block["kind"] == "legacy" and block.get("html") and re.match(pattern, source)
            ]
            reason = LAYOUTS[raw]
            address = None
        else:
            url = urlsplit(raw)
            require(
                reason in IMAGES
                and url.scheme == "https"
                and url.netloc == ("car.withnews.kr" if reason == "external" else "econmingle.com")
                and not url.query
                and not url.fragment
                and url.path.startswith("/")
                and not re.search(r'[\s<>"\\]', raw),
                "Review address drift",
            )
            candidates = [i for i, (_, source) in enumerate(blocks) if raw in source]
            address = raw
        candidates = [n for n in candidates if n not in used]
        require(
            len(candidates) == (remaining[raw] if address is None else 1) and candidates,
            "Ambiguous or missing source block",
        )
        if address is None:
            remaining[raw] -= 1
        number = candidates[0]
        used.add(number)
        block = blocks[number][0]
        if reason == "id-conflict":
            require(
                block["kind"] == "image" and block.get("asset") == item["actual"] != item["stated"],
                "Attachment resolution drift",
            )
        else:
            require(block["kind"] == "legacy", "Unexpected source block")
        yield dict(
            article=article["id"],
            number=number + 1,
            token=block["sourceKey"],
            reason=reason,
            stated=item["stated"],
            actual=item["actual"],
            url=address,
        )


def manifest():
    warnings = defaultdict(list)
    result = []
    count = search = 0
    for folder in (ARCHIVE, DELTA):
        for m in json.loads((folder / "review.json").read_bytes()):
            warnings[int(m["id"])].append(m)
    for p in posts():
        search += int(p["searchReview"])
        relevant = warnings.pop(p["id"], [])
        require(bool(relevant) == p["hold"], "Unexplained hold")
        if relevant:
            count += 1
            result.extend(resolve(p, relevant))
    require(not warnings and result, "Missing articles or no inspections")
    print(
        count,
        "articles for content review,",
        search,
        "for search review",
        dict(Counter(item["reason"] for item in result)),
    )
    return result


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--target", choices=["disposable", "vultr"])
    target = cli.parse_args().target
    issues = manifest()
    if target:
        print(
            apply(Target(target), "review.sql", issues),
            "new review issues. No decisions or publication changes.",
        )


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        raise SystemExit(str(exc))
