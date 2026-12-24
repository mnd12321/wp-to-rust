"""Verify every approved article anchor on numbered HTML and AMP pages over loopback."""

import argparse
import gzip
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
from http.client import HTTPConnection
from pathlib import Path
from time import monotonic
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from additions import capture, options
from comments import CONTACT, attachment, source
from media_http import get
from publication import ARCHIVE, DELTA, read_lines, require
from sitemaps import ORIGIN, SAVED
from snapshot_diff import STAMP, date, local
from supplement import approvals, check_reply_paths


def extend_threads(threads, additional):
    result = {t["article"]: dict(t, items=list(t["items"])) for t in threads}
    known = {row["id"] for t in threads for row in t["items"]}
    require(
        len(result) == len(threads) and len(known) == sum(t["total"] for t in threads),
        "Invalid frozen comment inventory",
    )
    check_reply_paths(threads, additional)
    for row in additional:
        t = result.get(row["article"])
        require(
            t is not None
            and t["total"] == row["expected"]
            and t["open"] == row["accepting"]
            and row["id"] not in known,
            "Unexpected comment or changed thread",
        )
        t["items"].append(row)
        known.add(row["id"])
    return [dict(t, total=len(t["items"])) for t in result.values()]


def rss_record(item):
    record = []
    for field in ("link", "guid", "{*}creator", "pubDate", "title"):
        values = item.findall(field)
        require(len(values) == 1, "Repeated or missing RSS field")
        v = (values[0].text or "").strip()
        if field == "pubDate":
            stamp = parsedate_to_datetime(v)
            require(stamp.utcoffset() is not None, "Missing RSS time zone")
            v = stamp.astimezone(timezone.utc).isoformat()
        record.append(sha256(v.encode()).hexdigest())
    return record


def compare_rss(port, receipt=None):
    data, headers = get("/comments/feed/", port=port)
    assert "application/rss+xml" in headers["content-type"]
    get("/comments/feed/", 304, port=port, **{"If-None-Match": headers["etag"]})
    before = (
        json.loads(local(receipt).read_bytes())
        if receipt
        else [
            rss_record(i)
            for i in XML.parse(SAVED / "commentfeed.body").getroot().findall("channel/item")
        ]
    )
    assert len({x[1] for x in before}) == 50
    after = XML.fromstring(data).findall("channel/item")
    assert len(after) == len(before) == 50
    for num, (a, b) in enumerate(zip(after, before, strict=True)):
        assert rss_record(a) == b, ("RSS item", num)
        assert not CONTACT.search(a.findtext("description", ""))
        assert "<script" not in a.findtext("{*}encoded", "").lower()
    print(
        "Comment RSS latest 50 titles, names, IDs, dates, exact links and cache validators OK",
        flush=True,
    )


def tasks(threads):
    paths = {
        p["id"]: p["path"] for root in [ARCHIVE, DELTA] for p in read_lines(root / "posts.jsonl.gz")
    }
    data = []
    for thread in threads:
        if not thread["total"]:
            continue
        groups = defaultdict(list)
        for row in sorted(thread["items"], key=lambda x: (x["published"], x["id"])):
            groups[row["parent"]].append(row)

        def order(root, items):
            items.append(root)
            for child in groups.get(root["id"], ()):
                order(child, items)

        actual = 0
        for index in range(0, len(groups[0]), 10):
            items = []
            for root in groups[0][index : index + 10]:
                order(root, items)
            data.append((paths[thread["article"]], index // 10 + 1, thread["total"], items))
            actual += len(items)
        assert actual == thread["total"]
    return data, paths


def visit(port, batch):
    seen = 0
    with closing(HTTPConnection("127.0.0.1", port, timeout=30)) as http:
        for path, page, total, replies in batch:
            for amp in ("", "?amp=1"):
                http.request(
                    "GET", f"{path}comment-page-{page}/" + amp, headers={"Accept-Encoding": "gzip"}
                )
                res = http.getresponse()
                raw = res.read()
                assert res.status == 200 and "noindex" in res.getheader("x-robots-tag", "")
                assert "no-store" in res.getheader("cache-control", "")
                body = (
                    gzip.decompress(raw) if res.getheader("content-encoding") == "gzip" else raw
                ).decode()
                assert ('rel="canonical" href="' + ORIGIN + path + '"') in body
                assert bool(amp) == ("<html amp" in body)
                meta = json.loads(
                    re.search(r'<script type="application/ld\+json">(.*?)</script>', body, re.S)[1]
                )
                assert meta["commentCount"] == total
                section = body.split('id="comments"', 1)[1].split("</section>", 1)[0]
                ids = re.findall(r'<li id="comment-(\d+)"', section)
                assert ids == [str(item["id"]) for item in replies], (
                    "Missing or misplaced historical anchor"
                )
                rendered = re.findall(
                    r'<li id="comment-\d+" class="response"( itemprop="comment")? itemscope itemtype="https://schema\.org/Comment">'
                    r'<div class="response-by"><span itemprop="author" itemscope itemtype="https://schema\.org/Person">'
                    r'<strong itemprop="name">(.*?)</strong></span><a [^>]+>'
                    r'<time itemprop="datePublished" datetime="([^"]+)">.*?</time></a></div><p itemprop="text">(.*?)</p>',
                    section,
                    re.S,
                )
                assert section.count('itemtype="https://schema.org/Comment"') == len(ids)
                assert "DiscussionForumPosting" not in body
                for item, (nested, author, posted, text) in zip(replies, rendered, strict=True):
                    assert bool(nested) == bool(item["parent"])
                    assert unescape(text) == item["content"] and unescape(author) == (
                        item["author"] if item["author"].strip() else "익명"
                    )
                    assert datetime.fromisoformat(posted) == datetime.fromisoformat(item["published"])
                    assert not CONTACT.search(unescape(text)) and not CONTACT.search(unescape(author))
                if not amp:
                    seen += len(ids)
    return seen


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("port", type=int, choices=[4280, 4281])
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--rss-only", action="store_true")
    modes.add_argument("--pages-only", action="store_true")
    cli.add_argument("--comment-rss", metavar="STAMP")
    options(cli)
    args = cli.parse_args()
    receipt = None
    extra = []
    if args.increment:
        folder = capture(args.increment)[0].parent
        extra = approvals(folder)
        if extra and not args.pages_only and not args.comment_rss:
            cli.error("Save the updated public RSS field digests first")
    if args.comment_rss:
        if not args.increment or args.pages_only:
            cli.error("--comment-rss requires an incremental RSS check")
        date(args.comment_rss, STAMP)
        require(args.comment_rss >= max(args.increment), "Stale public comment feed")
        receipt = folder / ("rss-comments-" + args.comment_rss + ".json")
    if not args.pages_only:
        compare_rss(args.port, receipt)
    if args.rss_only:
        return
    threads = extend_threads(source(), extra)
    data, paths = tasks(threads)
    linked = attachment()
    for suffix in ("", "comment-page-1/"):
        assert (
            get(linked["path"] + suffix, 301, port=args.port)[1]["location"] == paths[linked["article"]]
        )
    t0 = monotonic()
    print(len(data), "comment pages per format", flush=True)
    threads_count = 3 if args.port == 4280 else 4
    seen = 0
    with ThreadPoolExecutor(threads_count) as pool:
        for pos in range(0, len(data), 500):
            part = data[pos : pos + 500]
            checks = [
                pool.submit(visit, args.port, part[i::threads_count]) for i in range(threads_count)
            ]
            seen += sum(r.result() for r in checks)
            print(
                "Matched",
                pos + len(part),
                "pages per format",
                seen,
                "anchors",
                round(monotonic() - t0),
                "s",
                flush=True,
            )
    assert seen == sum(p["total"] for p in threads)
    print(seen, "approved article anchors verified across", 2 * len(data), "HTML/AMP documents OK")


if __name__ == "__main__":
    main()
