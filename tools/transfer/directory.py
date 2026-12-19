"""Build a public byline and tag directory strictly from existing offline evidence."""

import argparse
from collections import defaultdict
import gzip
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import re
import sys
from xml.etree import ElementTree as XML
from target import BASE, Target, TransferError
from ingest import apply

ROOT = "https://econmingle.com"
AUTHOR = re.compile(r"/author/[A-Za-z0-9_-]+/")
TAG = re.compile(r"(?:[A-Za-z0-9._-]|%[0-9a-f]{2})+")
HTTP = BASE / ".local/http"
DEV = BASE / ".local/dev"


class VisibleBylines(HTMLParser):
    """Trust only byline text linked to a known public author URL."""

    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.links = defaultdict(set)
        self.active = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            address = dict(attrs).get("href") or ""
            self.active = address if address in self.paths else None
            self.parts = []

    def handle_endtag(self, tag):
        if tag == "a" and self.active:
            name = "".join(self.parts).strip()
            if name:
                self.links[name].add(self.active.removeprefix(ROOT))
            self.active = None

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def authors(names):
    tree = XML.parse(HTTP / "author-sitemap.xml")
    paths = {
        n.text
        for n in tree.iterfind(".//{*}loc")
        if n.text and n.text.startswith(ROOT + "/author/") and AUTHOR.fullmatch(n.text[len(ROOT) :])
    }
    found = defaultdict(set)
    for name in (
        "archive_date",
        "article",
        "category",
        "comment",
        "tag",
        "search",
        "pop",
        "old71219",
        "old80045",
        "old70820",
        "article-10268",
        "article-77027",
        "article-81227",
        "nofeature1",
        "nofeature2",
    ):
        file = HTTP / (name + ".body")
        if not file.is_file():
            continue
        parser = VisibleBylines(paths)
        parser.feed(file.read_text())
        for label, links in parser.links.items():
            if label in names:
                found[label].update(links)
    if any(len(paths) != 1 for paths in found.values()):
        raise TransferError("Conflicting author paths")
    mapped = {n: next(iter(v)) for n, v in found.items()}
    if len(set(mapped.values())) != len(mapped):
        raise TransferError("Ambiguous profile URL")
    confirmed = DEV / "archive/confirmed-authors.json"
    if confirmed.is_file():
        from channels import Page

        records = json.loads(confirmed.read_text())
        if (
            len(records) != len(paths)
            or {ROOT + v["path"] for v in records} != paths
            or len(records) != len({v["byline"] for v in records})
        ):
            raise TransferError("Profile snapshot and author sitemap disagree")
        result = []
        for r in records:
            label, path = r["byline"], r["path"]
            if label not in names:
                continue
            if (
                mapped.get(label, path) != path
                or not label
                or len(label) > 80
                or "@" in label
                or not AUTHOR.fullmatch(path)
            ):
                raise TransferError("Inconsistent public byline")
            page = Page(
                confirmed.parent / "public" / ("author-" + sha256(path.encode()).hexdigest() + ".html")
            )
            canonical = [k.get("href") for k in page.lookup("link", "rel", "canonical")]
            title = re.search(r"<title>([^<]+)</title>", page.source)
            bio = re.search(
                r'class="[^"]*dynamic-author-description[^"]*"[^>]*>([^<>]*)</div>', page.source, re.S
            )
            description = page.lookup("meta", "name", "description")
            if (
                canonical != [ROOT + path]
                or not title
                or label not in unescape(title[1])
                or not bio
                or len(description) > 1
            ):
                raise TransferError("Unverified author page")
            summary = unescape(bio[1]).strip()
            desc = description[0]["content"] if description else ""
            if any("@" in v or len(v) > 2000 for v in (summary, desc)):
                raise TransferError("Profile requires manual review")
            result.append(
                dict(
                    kind="author",
                    byline=label,
                    path=path,
                    summary=summary,
                    title=unescape(title[1]),
                    description=desc,
                )
            )
        if len(result) != len(names):
            raise TransferError("Missing published profiles")
        return result
    # Only use the biography on the exact profile page. Never synthesize another byline or photo.
    page = (HTTP / "author.body").read_text()
    summaries = {}
    canonical = re.search(r'<link[^>]*rel="canonical"[^>]*href="([^"]+)"', page)
    body = re.search(r'class="[^"]*dynamic-author-description[^"]*"[^>]*>([^<>]+)</div>', page, re.S)
    if body and canonical and canonical[1] in paths:
        summary = unescape(body[1].strip())
        if len(summary) <= 2000 and "@" not in summary:
            summaries[canonical[1].removeprefix(ROOT)] = summary
    return [
        dict(kind="author", byline=n, path=p, summary=summaries.get(p, ""))
        for n, p in sorted(mapped.items())
    ]


def build(sample):
    tags = {}
    names = set()
    with gzip.open(DEV / "archive/metadata.jsonl.gz", "rt") as lines:
        for raw in lines:
            article = json.loads(raw)
            names.add(article["author"])
            for term in article["terms"]:
                if term["kind"] != "post_tag":
                    continue
                slug = term["slug"]
                label = unescape(term["name"])
                if (
                    not TAG.fullmatch(slug)
                    or slug in (".", "..")
                    or len(slug) > 640
                    or not label
                    or len(label) > 150
                    or tags.setdefault(label, slug) != slug
                ):
                    raise TransferError("Invalid or conflicting public tag")
    if len(set(tags.values())) != len(tags):
        raise TransferError("Ambiguous tag URLs")
    if sample:
        docs = [
            article["doc"]
            for article in json.loads((DEV / "sample/normalized.json").read_bytes())["articles"]
        ]
        labels = {t for d in docs for t in d["tags"]}
        required = {d["author"] for d in docs}
        if not required <= names or not labels <= tags.keys():
            raise TransferError("Sample changed")
        names = required
        tags = {k: v for k, v in tags.items() if k in labels}
    people = authors(names)
    result = people + [dict(kind="tag", slug=slug, name=name) for name, slug in sorted(tags.items())]
    return result, dict(
        authors=len(people),
        unconfirmed=len(names) - len(people),
        tags=len(tags),
        biographies=sum(bool(row["summary"]) for row in people),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["sample", "archive"])
    parser.add_argument("--target", choices=["check", "disposable", "vultr"], default="check")
    args = parser.parse_args()
    data, stats = build(args.mode == "sample")
    if args.target != "check":
        if stats["unconfirmed"]:
            raise TransferError("Unverified author links must be held for review")
        stats["inserted"] = apply(Target(args.target), "directory.sql", data)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Could not validate the private directory inputs.")
