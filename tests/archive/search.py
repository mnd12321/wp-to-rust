"""Validate both SSR heads against the private, offline article and SEO snapshots."""

import argparse
import csv
import gzip
import json
import os
import re
import sys
import tempfile
from contextlib import ExitStack
from datetime import datetime
from html import escape, unescape
from html.parser import HTMLParser
from itertools import chain
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / ".local"
OUT = ROOT / "dev/archive"
PRIOR = ROOT / "analysis"
ORIGIN = "https://econmingle.com"


class Head(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = {}
        self.repeated = set()
        self.article_tags = []
        self.keys = set()
        self.subscriptions = []
        self.values = []
        self.node = None
        self.feed(text.partition("</head>")[0])
        self.close()

    def seen(self, key):
        key = key.lower()
        if key in self.keys:
            self.repeated.add(key)
        self.keys.add(key)

    def handle_starttag(self, tag, pairs):
        info = dict(pairs)
        if tag == "title" or (tag == "script" and info.get("type") == "application/ld+json"):
            self.node = tag
            self.buffer = []
        if (
            tag == "link"
            and info.get("rel") == "alternate"
            and info.get("type") == "application/rss+xml"
        ):
            self.subscriptions.append(info["href"])
        if tag in {"meta", "link"}:
            key = info.get("property") or info.get("name") or info.get("rel")
            if key:
                self.seen(key)
                if key.lower() == "article:tag":
                    self.article_tags.append(info.get("content"))
            if key and key not in {"article:tag", "alternate"}:
                self.tags.setdefault(key, info.get("content") or info.get("href"))

    def handle_endtag(self, tag):
        if tag == self.node:
            text = "".join(self.buffer)
            if tag == "title":
                self.seen(tag)
                self.tags[tag] = text
            else:
                self.values.append(json.loads(text))
            self.node = None

    def handle_data(self, data):
        if self.node:
            self.buffer.append(data)


def samples():
    for name in [
        "article",
        "old71219",
        "old80045",
        "old70820",
        "nofeature1",
        "nofeature2",
        "article-77027",
        "article-81227",
        "article-10268",
    ]:
        tags = Head((ROOT / "http" / f"{name}.body").read_text()).tags
        yield tags["canonical"], tags


def reading_time(doc):
    count = 0
    for block in doc["blocks"]:
        if (
            block["kind"] == "paragraph"
            and block.get("sourceKey")
            and block.get("html", "").strip(" \t\r\n") in ('[with_ad type="1"]', '[with_ad type="2"]')
        ):
            continue
        if block["kind"] == "image":
            texts = (block.get("caption") or "", block.get("credit") or "")
        else:
            texts = (unescape(re.sub(r"<[^>]+>", "", block.get("html") or "")),)
        # Python word characters also include letter numbers such as Ⅱ.
        for text in texts:
            for term in re.findall(r"[^\W\d_]+", text):
                if term.isalpha():
                    count += 1
                else:
                    count += sum(
                        char.isalpha() and (not pos or not term[pos - 1].isalpha())
                        for pos, char in enumerate(term)
                    )
    return f"{count // 200}분" if count >= 200 else "1분 미만"


def schema_headline(doc):
    title = doc["title"].strip()
    if doc.get("seoTitle") == title + " - 이콘밍글":
        title = doc["seoTitle"]
    return re.sub(r"[\x00-\x08\x0b\x0e-\x1f\x7f]", "", title)


def verify(post, row, amp, old, prior, *, parsed=None, videos=0, release=False):
    assert row["id"] == post["id"] and row["amp"] is amp
    doc = post["doc"]
    head = parsed or Head(row["html"])
    tags = head.tags
    url = ORIGIN + post["path"]
    assert tags["canonical"] == tags["og:url"] == url
    assert tags["theme-color"] == "#0b2536"
    assert tags["shortlink"] == ORIGIN + "/?p=" + str(post["id"])
    assert sorted(head.subscriptions) == sorted(
        [ORIGIN + "/feed/", ORIGIN + "/comments/feed/", url + "feed/"]
    )
    assert tags["twitter:site"] == tags["twitter:creator"] == "@econmingle"
    assert tags["twitter:label1"] == "작성자" and tags["twitter:data1"] == doc["author"].strip()
    assert tags["twitter:label2"] == "읽을 시간" and tags["twitter:data2"] == (
        post.get("readingTime") or reading_time(doc)
    )
    assert tags.get("amphtml") == (None if amp else url + "?amp=1")
    assert tags["robots"] == (
        "follow, index, max-snippet:-1, max-video-preview:-1, max-image-preview:large"
        if release
        else "noindex,nofollow"
    )

    def entered(value):
        return re.sub(r"^[^\S\u00a0]+|[^\S\u00a0]+$", "", value) if value.strip() else ""

    title = entered(doc["seoTitle"]) or doc["title"].strip()
    assert title == tags["title"] == tags["og:title"] == tags["twitter:title"]
    description = tags["description"]
    assert description and description == tags["og:description"] == tags["twitter:description"]
    assert not re.search(r"%[a-z_]+%|AI로 자동 요약", title + description, re.I)
    explicit = entered(doc["seoDescription"]) or entered(doc["excerpt"])
    if explicit:
        assert re.sub(r"[ \t\r\n\f\v]+", " ", explicit) == description
    if url in old:
        source = old[url]
        assert title == source["title"] == source["og:title"] == source["twitter:title"]
        assert (source["description"] != description) is post["searchReview"]
    if str(post["id"]) in prior:
        assert (description != prior[str(post["id"])]["description"]) is post["searchReview"]
    article, crumbs, *extras = head.values
    assert len(extras) == videos and all(v["@type"] == "VideoObject" for v in extras)
    binding = post.get("videoSchema")
    suffix = ("#schema-" + str(binding["article"])) if binding else "#richSnippet"
    assert article["@type"] == "NewsArticle" and article["@id"] == url + suffix
    if binding:
        assert len(extras) == 1 and extras[0]["@id"] == url + "#schema-" + str(binding["clip"])
        assert extras[0]["isPartOf"]["@id"] == article["@id"]
    assert article["name"] == article["headline"] == schema_headline(doc)
    assert article["description"] == description
    surface = ORIGIN + post["social"]["path"] if post.get("social") else article["image"]["url"]
    assert surface == tags["og:image"] == tags["twitter:image"]
    assert article["author"]["name"] == doc["author"].strip()
    assert article["mainEntityOfPage"]["url"] == url
    assert article["mainEntityOfPage"]["@id"] == url + "#webpage"
    assert crumbs["@id"] == url + "#breadcrumb" and crumbs["itemListElement"][-1]["item"] == url
    published, modified = [datetime.fromisoformat(post[k]) for k in ("published", "modified")]
    assert article["datePublished"] == tags["article:published_time"]
    assert article["dateModified"] == tags["article:modified_time"]
    assert datetime.fromisoformat(article["datePublished"]) == published
    assert datetime.fromisoformat(article["dateModified"]) == max(published, modified)
    return title, description


def report(queue, ledger):
    """No external links, scripts, remote resources, retired text or inline event handlers."""
    assert len(ledger) == len(queue) == 83
    fd, name = tempfile.mkstemp(dir=OUT)
    with os.fdopen(fd, "w") as f:
        f.write("""<!doctype html><html lang=ko><meta charset=utf-8>
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
        <meta name=viewport content="width=device-width, initial-scale=1">
        <title>이콘밍글 검색 설명 검토</title>
        <style>body{font:16px/1.65 system-ui;margin:4em auto;max-width:740px;padding:0 24px;color:#152641}
        article{border-top:1px solid #ccd6e3;padding:25px 0;break-inside:avoid}h2{font-size:19px;margin:.3em 0}
        small{color:#416183}strong{color:#1454ae}code{display:block;overflow-wrap:anywhere;font-size:12px}
        p{margin:.3em 0 1em}header{margin-bottom:32px}h1{letter-spacing:-.03em;line-height:1.3}
        </style><header><strong>이콘밍글 편집실</strong><h1>초기 자료 검색 설명 · 83건</h1>
        <p>최초 이관 당시 등록된 항목만 표시합니다. 추가 대조 결과를 포함한 전체 목록은 편집실 검수함에서 확인하세요.
        글에 맞는 설명을 편집실에서 입력하면 자동 문구보다 우선합니다.</p>
        <small>내부 검토용 · 발행 전 · 검색 유입 상위 기사를 먼저 표시합니다.</small></header>""")
        for i, row in enumerate(ledger, 1):
            ident = int(row[1])
            title, snippet, path = queue[ident]
            assert row[2] == ORIGIN + path
            f.write(
                f'<article id="p{ident}"><small>{i:02} / 83 · 기사 {ident} · {len(snippet)}자</small>'
                f"<h2>{escape(title)}</h2><p>{escape(snippet)}</p><code>{escape(path)}</code></article>"
            )
        f.write("</html>")
    os.replace(name, OUT / "seo-replacements.html")


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--combined", action="store_true")
    args = parser.parse_args()
    old = dict(samples())
    assert len(old) == 9
    prior = json.loads((PRIOR / "fallback-heads.json").read_text())
    with (PRIOR / "seo-review.csv").open(encoding="utf-8-sig") as handle:
        ledger = list(csv.reader(handle))[1:]
    urls, ids, queue = set(), set(), {}
    rows = iter(sys.stdin.buffer)
    with ExitStack() as handles:
        roots = [OUT, OUT / "delta"] if args.combined else [OUT]
        src = (handles.enter_context(gzip.open(root / "posts.jsonl.gz")) for root in roots)
        for raw in chain.from_iterable(src):
            post = json.loads(raw)
            ident = post["id"]
            try:
                result = [verify(post, json.loads(next(rows)), amp, old, prior) for amp in (False, True)]
                assert result[0] == result[1]
            except Exception:
                print("Head mismatch on post", ident, file=sys.stderr)
                raise
            assert ident not in ids
            urls.add(ORIGIN + post["path"])
            ids.add(ident)
            if post["searchReview"]:
                queue[ident] = (*result[0], post["path"])
    assert next(rows, None) is None
    assert len(urls) == len(ids) == (10389 if args.combined else 10388) and set(old) <= urls
    assert len(prior) == 88 and set(map(int, prior)) <= ids
    report(queue, ledger)
    print(
        f"{len(urls) * 2} heads, {len(old)} saved pages, {len(prior)} saved descriptions, {len(queue)} editorial reviews OK"
    )


if __name__ == "__main__":
    main()
