"""Check the five cross-links separately from SQL and from the SEO head digests."""

import re
from collections import defaultdict
from datetime import datetime
from html import unescape


def recommendations(posts):
    compact = []
    for p in posts:
        d = p["doc"]
        compact.append(
            (
                datetime.fromisoformat(p["published"]),
                p["id"],
                p["path"],
                d.get("category") or "economy",
                {s.lower() for s in d.get("tags", [])},
            )
        )
    compact.sort(key=lambda row: row[:2], reverse=True)
    by_tag = defaultdict(list)
    by_section = defaultdict(list)
    # Six candidates per group allow for the exclusion of the current article.
    for rank, (_, _, _, section, tags) in enumerate(compact):
        for group in [by_section[section], *(by_tag[k] for k in tags)]:
            if len(group) < 6:
                group.append(rank)
    picks = {}
    latest = range(min(len(compact), 6))
    for rank, (_, i, _, section, tags) in enumerate(compact):
        shared = sorted({r for k in tags for r in by_tag[k]})
        unique = dict.fromkeys([*shared, *by_section[section], *latest])
        del_self = [r for r in unique if r != rank][:5]
        picks[i] = [compact[r][1:3] for r in del_self]
    assert len(picks) == len(compact)
    return picks


def check(html, expected):
    marker = '<aside data-related="true"'
    assert html.count(marker) == 1
    cards, end, _ = html.split(marker, 1)[1].partition("</aside>")
    assert end and cards.count("<a ") == len(expected)
    links = re.findall(r'<a class="card rail" href="([^"]+)" data-story="([0-9]+)">', cards)
    assert [(int(k), unescape(path)) for path, k in links] == expected, "Wrong related article or order"
