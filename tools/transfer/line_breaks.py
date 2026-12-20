"""Only accept a one-space restoration at exact, independently attested paragraph breaks."""

import re

from publication import digest, posts, require
from snapshot_diff import baseline


def boundary(a, b):
    # A unit, price, split number or English word needs separate review.
    return bool(re.fullmatch(r"(?:[가-힣][가-힣A-Za-z]|[A-Za-z?!.][가-힣])", a + b))


def candidate(post, row, old):
    d = post["doc"]
    if (
        post["id"] != row["id"]
        or post["hash"] != row["sha"]
        or post["searchReview"]
        or not old
        or row["meta"].get("rank_math_description", "") not in ("", "%excerpt%")
        or row["excerpt"]
        or d["excerpt"]
        or d["seoDescription"]
        or not d["blocks"]
        or not post["source"]
    ):
        return None
    first = d["blocks"][0]
    html = first.get("html", "")
    if (
        first["kind"] != "paragraph"
        or "<br>" not in html
        or html not in post["source"][0]
        or first.get("sourceKey") != digest(f"{post['id']}/0/{post['source'][0]}")
        or digest("".join(post["source"])) != post["hash"]
    ):
        return None
    # No whole-string whitespace stripping, fuzzy matching or truncated prefixes.
    segments = re.sub(r"</?strong>", "", html).split("<br>")
    if (
        any(not s or any(c in s for c in "<>&") or s != " ".join(s.split()) for s in segments)
        or "".join(segments) != old
        or not all(boundary(a[-1], b[0]) for a, b in zip(segments, segments[1:]))
    ):
        return None
    result = " ".join(segments)
    return result if len(result) <= 160 else None


def cases(heads):
    if not heads:
        return {}
    eligible = {
        r["id"]: r
        for r in baseline()
        if not r["excerpt"] and r["meta"].get("rank_math_description", "") in ("", "%excerpt%")
    }
    result = {}
    for post in posts():
        i = post["id"]
        if i not in eligible or i not in heads:
            continue
        old = heads[i]["description"]
        restored = candidate(post, eligible[i], old)
        if restored is not None:
            require(i not in result, "Duplicate description receipt")
            result[i] = (old, restored)
    return result
