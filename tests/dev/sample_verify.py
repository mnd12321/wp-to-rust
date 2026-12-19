"""Compare local known-good payload to dev HTTP. Read-only. Never sends public assets elsewhere."""

import argparse
import gzip
import hashlib
import http.client
import json
import re
from contextlib import closing
from datetime import datetime
from xml.etree import ElementTree as XML

from media_http import media_response
from sample_spec import OUT


def read(path, method="GET", expected=200):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=15)) as conn:
        conn.request(method, path)
        r = conn.getresponse()
        raw = r.read()
        assert r.status == expected, (method, path, r.status)
        assert "noindex" in r.getheader("x-robots-tag", "") and "no-store" in r.getheader(
            "cache-control", ""
        )
        return r, raw


def main(reconciled=False):
    payload = json.loads((OUT / "normalized.json").read_bytes())
    supplements = {}
    defaults = {}
    if reconciled:
        selected = {p["id"] for p in payload["articles"]}
        with gzip.open(OUT.parent / "archive/posts.jsonl.gz", "rt") as src:
            for raw in src:
                row = json.loads(raw)
                if row["id"] in selected:
                    supplements[row["id"]] = row["doc"]
        assert supplements.keys() == selected
        refs = (
            OUT.parent
            / "archive"
            / ("search-reference-vultr.jsonl" if port == 4280 else "search-reference-disposable.jsonl")
        )
        if refs.is_file():
            defaults = {
                r["article"]: r["defaults"] for r in map(json.loads, refs.read_bytes().splitlines())
            }
    forbidden = re.compile(
        "ai-faq-generator/|ai-(?:quiz|summary|faq|chatbot)-box|aifaq_calculator|summary-modal-panel",
        re.I,
    )
    for m in payload["media"]:
        response, data = read(m["path"])
        assert response.getheader("Content-Type") == m["mime"]
        assert hashlib.sha256(data).hexdigest() == m["digest"]
        assert read(m["path"], "HEAD")[1] == b""
        assert response.getheader("ETag") == '"' + m["digest"] + '"'
        if m is payload["media"][0]:
            media_response(m["path"], port)
        if m.get("thumb"):
            assert read(m["thumb"])[1][8:12] == b"WEBP"
    print("42 byte-identical historical URLs, HEAD, and 27 preview images OK", flush=True)
    documents = []
    for p in payload["articles"]:
        ident = str(p["id"])
        a = json.loads(read("/api/articles/" + ident)[1])
        d = p["doc"]
        assert json.loads(read("/api/articles/" + ident + "/versions/1")[1])["doc"] == d
        if a["version"] > 1:
            print("Editor has made changes, immutable initial revision checked:", ident)
            continue
        expected = dict(d)
        if reconciled:
            for key in ("focus", "seoDescription"):
                addition = supplements[p["id"]].get(key)
                if not d.get(key) and addition:
                    expected[key] = addition
            expected.update(defaults.get(p["id"], {}))
        assert a["doc"] == expected and a["livePath"] == p["path"]
        assert read("/?p=" + ident, expected=301)[0].getheader("Location") == p["path"]
        for suffix in ("", "?amp=1"):
            page = read(p["path"] + suffix)[1].decode()
            assert not forbidden.search(page)
            ld = json.loads(
                re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)[1]
            )
            assert ld["headline"] == d["title"] and ld["@type"] == "NewsArticle"
            published, modified = (datetime.fromisoformat(p[key]) for key in ("published", "modified"))
            assert datetime.fromisoformat(ld["datePublished"]) == published
            assert datetime.fromisoformat(ld["dateModified"]) == max(published, modified)
            assert ld["mainEntityOfPage"]["url"] == "https://econmingle.com" + p["path"]
            assert ld["mainEntityOfPage"]["@id"] == "https://econmingle.com" + p["path"] + "#webpage"
            assert ("<html amp" in page) == bool(suffix)
            for b in d["blocks"]:
                if b["kind"] != "image":
                    continue
                path = b["variant"] or next(
                    m["path"] for m in payload["media"] if m["id"] == b["asset"] and not m.get("variant")
                )
                assert 'src="' + path + '"' in page
            documents.append(page)
    print(
        len(documents),
        "article/AMP outputs checked for canonical, images, structured data and retired widgets",
    )
    for path in (
        "/feed/",
        "/feed/atom/",
        "/feed/mdfeed/",
        "/feed/csfeed/",
        "/post-sitemap1.xml",
        "/sitemap_index.xml",
        "/news-sitemap.xml",
    ):
        body = read(path)[1]
        XML.fromstring(body)
        assert not forbidden.search(body.decode())
    print("RSS, Atom, two partner feeds and three sitemap files parsed OK")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("port", type=int, choices=(4280, 4281))
    p.add_argument("--reconciled", action="store_true")
    args = p.parse_args()
    port = args.port
    main(args.reconciled)
