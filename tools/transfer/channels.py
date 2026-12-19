"""Reconcile the publisher's archived public integrations without running any captured code."""

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

from ingest import apply
from target import BASE, Target, TransferError

SAVED = BASE / ".local/http"
ARTICLES = (
    "article.body",
    "article-10268.body",
    "article-77027.body",
    "article-81227.body",
    "old70820.body",
    "old71219.body",
    "old80045.body",
    "nofeature1.body",
    "nofeature2.body",
)
LISTS = ("home.html", "author.body", "category.body", "tag.body", "search.body", "contact.body")
AMP = "amp_query.body"


class Page(HTMLParser):
    def __init__(self, file: Path):
        super().__init__()
        self.source = file.read_text(encoding="utf-8")
        self.tags = {}
        self.feed(self.source)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.setdefault(tag, []).append(dict(attrs))

    def lookup(self, tag, key, value):
        return [d for d in self.tags.get(tag, []) if d.get(key) == value]

    def scripts(self):
        return [urlsplit(d["src"]) for d in self.tags.get("script", []) if d.get("src")]


def require(condition):
    if not condition:
        raise TransferError("Unexpected publisher settings in offline sources. Import stopped.")


def one(values):
    values = list(values)
    require(len(values) == 1)
    return values[0]


def extract(root=SAVED):
    settings = {}
    for name in (*ARTICLES, *LISTS, AMP):
        page = Page(root / name)
        source = page.source
        amp = name == AMP
        article = name in ARTICLES
        gtm = one(set(re.findall(r"\bGTM-[A-Z0-9]{6,16}\b", source)))
        iframe = one(
            d
            for d in page.tags.get("amp-iframe" if amp else "iframe", [])
            if "www.googletagmanager.com/ns.html?" in d.get("src", "")
        )
        require(iframe["src"] == "https://www.googletagmanager.com/ns.html?id=" + gtm)
        current = {
            "google": [m["content"] for m in page.lookup("meta", "name", "google-site-verification")],
            "naver": one(page.lookup("meta", "name", "naver-site-verification"))["content"],
            "container": gtm,
        }
        require(len(set(current["google"])) == len(current["google"]) == 3)
        require(all(re.fullmatch(r"[A-Za-z0-9_-]{43}", v) for v in current["google"]))
        require(re.fullmatch(r"[a-fA-F0-9]{40}", current["naver"]))
        if not amp:
            scripts = page.scripts()

            def param(host, path, key):
                url = one(u for u in scripts if u.hostname == host and u.path == path)
                require(url.scheme == "https")
                return one(parse_qs(url.query)[key])

            current["analytics"] = ga = param("www.googletagmanager.com", "/gtag/js", "id")
            require(re.fullmatch(r"G-[A-Z0-9]{8,16}", ga))
            require(source.count("gtag('config', '" + ga + "'") == 1)
            require(source.count("window,document,'script','dataLayer','" + gtm + "'") == 1)
            require(source.count("gtag('event', 'view_post'") == int(article))
            current["client"] = param(
                "pagead2.googlesyndication.com", "/pagead/js/adsbygoogle.js", "client"
            )
            require(re.fullmatch(r"ca-pub-\d{16}", current["client"]))
            current["publisher"] = one(
                re.findall(r"//cdn\.taboola\.com/libtrc/([A-Za-z0-9_-]+)/loader\.js", source)
            )
            current["push"] = one(
                re.findall(
                    r"https://cdn\.taboola\.com/webpush/publishers/([0-9]+)/taboola-push-sdk\.js", source
                )
            )
            require(source.count("_taboola.push({article:'auto'})") == 1)
            require(source.count("_taboola.push({flush: true})") == 1)
            if article:
                require(source.count("mode: 'alternating-thumbnails-a'") == 1)
                require(source.count("placement: 'Below Article Thumbnails'") == 1)
                require(source.count("target_type: 'mix'") == 1)
        else:
            require(not page.tags.get("amp-analytics"))
            require(not page.tags.get("amp-auto-ads"))
        if article or amp:
            ad = one(
                page.lookup("amp-ad", "type", "adsense")
                if amp
                else page.lookup("ins", "class", "adsbygoogle")
            )
            require(ad["data-ad-client"] == settings.get("client", current.get("client")))
            current["slot"] = ad["data-ad-slot"]
            require(re.fullmatch(r"\d{6,14}", current["slot"]))
            if amp:
                require((ad["width"], ad["height"], ad["layout"]) == ("336", "280", "fixed"))
            else:
                require((ad["data-ad-format"], ad["data-full-width-responsive"]) == ("auto", "true"))
            embed = one(page.lookup("amp-embed", "type", "taboola"))
            require(embed["data-publisher"] == settings.get("publisher", current.get("publisher")))
            require(
                embed["data-mode"] == "alternating-thumbnails-a"
                and embed["data-placement"] == "Below Article Thumbnails AMP"
            )
            require(embed["data-target_type"] == "mix" and embed["data-article"] == "auto")
        for key, value in current.items():
            require(settings.setdefault(key, value) == value)
    ads = (root / "ads.body").read_bytes()
    require(ads == (root / "ads-short.body").read_bytes() and 0 < len(ads) < 65536)
    require(ads.isascii() and re.fullmatch(rb"[ a-zA-Z0-9._,\r\n-]+", ads))
    settings["ads"] = ads.decode("ascii")
    records = [list(map(str.strip, line.split(","))) for line in settings["ads"].splitlines()]
    require(all(len(row) in (3, 4) and row[2].upper() in ("DIRECT", "RESELLER") for row in records))
    require(any(row[:3] == ["google.com", settings["client"][3:], "DIRECT"] for row in records))
    return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["disposable", "vultr"])
    args = parser.parse_args()
    config = extract()
    print(
        f"{len(ARTICLES) + len(LISTS) + 1} saved pages, GA, GTM, AdSense, Taboola, verification and {len(config['ads'].splitlines())} ads.txt rows consistent"
    )
    if args.target:
        target = Target(args.target)
        inserted = apply(target, "channels.sql", [config])
        require(json.loads(target.sql("SELECT profile FROM channel_config WHERE singleton")) == config)
        print(f"Private configuration inserted {inserted}. Readback OK. No tags activated.")


if __name__ == "__main__":
    try:
        main()
    except TransferError as e:
        sys.exit(str(e))
    except Exception:
        sys.exit("Unable to verify captured channel settings.")
