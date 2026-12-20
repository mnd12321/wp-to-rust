"""Build a local allowlist from frozen records, independently of access logs."""

import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from aliases import aliases
from publication import combined_directory, posts, require
from readership import token
from sitemaps import SAVED
from verify_comments import source, tasks
from verify_lists import page_url


def registry(routes=None):
    table = {}

    def add(path, group):
        identity = token(path)
        if routes is not None:
            require(routes.setdefault(identity, path) == path, "Conflicting decoded addresses")
        require(
            identity and table.setdefault(identity, group) == group, "Invalid or ambiguous public route"
        )

    directory = combined_directory()
    tags = {t["name"].lower(): t["slug"] for t in directory if t["kind"] == "tag"}
    reporters = {a["byline"]: a["path"] for a in directory if a["kind"] == "author"}
    by_section = Counter()
    for p in posts():
        add(p["path"], "article")
        add(p["path"] + "amp/", "amp_path")
        day = (
            datetime.fromisoformat(p["published"])
            .astimezone(timezone(timedelta(hours=9)))
            .strftime("%Y/%m/%d")
        )
        doc = p["doc"]
        groups = {("home", "/"), ("author", reporters[doc["author"]])}
        groups.update(("tag", "/tag/" + tags[t.lower()] + "/") for t in doc.get("tags", []))
        groups.update(
            ("category", "/category/" + t + "/")
            for t in {doc["category"], *(doc.get("categories") or [])}
        )
        groups.update(("date", "/" + day[:n] + "/") for n in (4, 7, 10))
        by_section.update(groups)
    for (group, base), size in by_section.items():
        for n in range(1, (size + 9) // 10 + 1):
            add(page_url(base, n), group)
        if group in ("category", "tag", "author"):
            for kind in ("feed/", "feed/atom/"):
                add(base + kind, group + "_feed")
    for path, page, _, _ in tasks(source())[0]:
        add(f"{path}comment-page-{page}/", "comment_page")
    for a in aliases():
        add(a["path"], "old_slug")
        add(a["path"] + "amp/", "old_slug")
    for path in ("/feed/", "/feed/atom/", "/feed/csfeed/", "/feed/mdfeed/"):
        add(path, "feed")
    for name, group in (("page-sitemap", "info"), ("sitemap_index", "sitemap")):
        for loc in ET.parse(SAVED / (name + ".xml")).iterfind("./{*}*/{*}loc"):
            path = urlsplit(loc.text).path
            if path != "/":
                add(path, group)
    add("/sitemap_index.xml", "sitemap")
    add("/robots.txt", "robots")
    return table


if __name__ == "__main__":
    print(dict(Counter(registry().values())))
