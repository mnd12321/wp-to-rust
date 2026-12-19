"""Reconcile published information pages, their public metadata and location entry.
Only pre-captured files are consumed. No WordPress code, form logs or secrets.
"""

import argparse
import html
import json
import re
import sys
from datetime import datetime
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from channels import Page, one
from ingest import apply, encode_route
from target import BASE, Target, TransferError

ORIGIN = "https://econmingle.com"
SAVED = BASE / ".local/http"
ARCHIVE = BASE / ".local/dev/archive"
PAGES = ("/about/", "/privacy/", "/terms/", "/contact/", "/youthpolicy/", "/editorial-guidelines/")
ELEMENTS = {"p", "h2", "ol", "ul", "li", "strong", "figure", "table", "tbody", "tr", "th", "td", "a"}
TAGS = {
    "og:locale",
    "og:type",
    "og:title",
    "og:description",
    "og:url",
    "og:site_name",
    "og:updated_time",
    "og:image",
    "og:image:secure_url",
    "og:image:width",
    "og:image:height",
    "og:image:alt",
    "og:image:type",
    "article:published_time",
    "article:modified_time",
    "description",
    "keywords",
    "twitter:card",
    "twitter:title",
    "twitter:description",
    "twitter:site",
    "twitter:creator",
    "twitter:image",
    "twitter:label1",
    "twitter:data1",
}


def require(condition):
    if not condition:
        raise TransferError("Information page and archived public evidence disagree")


def media_path(url, references):
    parsed = urlsplit(url)
    require(url.startswith(ORIGIN + "/wp-content/uploads/") and not (parsed.query or parsed.fragment))
    digest, wire = encode_route(
        unquote(parsed.path.removeprefix("/wp-content/uploads/"), errors="strict")
    )
    require(parsed.path in {wire, unquote(wire)})
    references.add(digest.hex())
    return parsed.path


class Blocks(HTMLParser):
    """Parse a tiny typed vocabulary instead of interpolating stored HTML."""

    def __init__(self, image):
        super().__init__()
        self.image = image
        self.events = []
        self.stack = []
        self.icon = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "svg":
            require(not self.icon)
            self.icon = True
        elif self.icon:
            require(tag == "path")
        elif tag in ELEMENTS:
            if tag == "a":
                require(attrs.get("href") in (ORIGIN + "/contact", ORIGIN + "/contact/"))
            self.events.append(["open", tag])
            self.stack.append(tag)
        elif tag == "br":
            self.events.append(["br", ""])
        elif tag == "img":
            require(self.image and attrs.get("src") == ORIGIN + self.image["src"])
            self.events.append(["image", ""])
        else:
            require(tag == "span")

    def handle_endtag(self, tag):
        if tag == "svg":
            require(self.icon)
            self.icon = False
        elif tag not in ("span", "path", "br", "img"):
            require(self.stack and self.stack.pop() == tag)
            self.events.append(["close", tag])

    def handle_data(self, data):
        require(not self.icon or not data.strip())
        if self.icon or (not self.stack and not data.strip()):
            return
        if data.strip() == '[fluentform id="3"]':
            self.events.append(["contact", ""])
        else:
            require("[fluentform" not in data)
            self.events.append(["text", data])


def consent(article):
    labels = re.findall(r"<label\b[^>]*>(.*?)</label>", article, re.DOTALL)
    raw = one([label for label in labels if "terms-n-condition" in label])
    require(all(s in article for s in ('name="email"', 'name="message"', 'name="names[last_name]"')))
    require(not re.search(r"<(?:script|style|iframe)\b", raw, re.IGNORECASE))
    parts = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<(?:br\b[^>]*|/p)>", "\n", raw)))
    text = "\n".join(piece.strip() for piece in parts.splitlines() if piece.strip())
    require(50 <= len(text) <= 4000)
    return text


def page_row(row, entries):
    path = row["path"]
    key = sha256(path.encode()).hexdigest()
    page = Page(ARCHIVE / "public" / f"page-{key}.html")
    entry = entries[path]
    require(one(page.lookup("link", "rel", "canonical"))["href"] == ORIGIN + path)
    require(one(page.lookup("link", "rel", "amphtml"))["href"] == ORIGIN + path + "?amp=1")
    require("noindex" not in one(page.lookup("meta", "name", "robots"))["content"])
    title = html.unescape(one(re.findall(r"<title>(.*?)</title>", page.source, re.DOTALL)))
    require(
        title == row["title"]
        and datetime.fromisoformat(entry.findtext("{*}lastmod"))
        == datetime.fromisoformat(row["modified"])
    )
    meta = {}
    for attr in page.tags["meta"]:
        name = attr.get("property") or attr.get("name")
        if name in TAGS:
            require(name not in meta)
            meta[name] = attr["content"]
    require(
        meta["og:url"] == ORIGIN + path and meta["og:title"] == title and meta["twitter:title"] == title
    )
    require((path == "/contact/") == ("description" not in meta))
    require(meta["og:image"] == meta["twitter:image"] == meta["og:image:secure_url"])
    references = set()
    media_path(meta["og:image"], references)
    article = page.source.split("<article", 1)[1].split("</article>")[0]
    image = None
    indexed = None
    images = [i for i in page.tags.get("img", []) if i.get("src") and i["src"] in article]
    if path == "/about/":
        tag = one(images)
        image = {
            "src": media_path(tag["src"], references),
            "width": int(tag["width"]),
            "height": int(tag["height"]),
            "alt": tag.get("alt", ""),
        }
        indexed = media_path(one(entry.findall("{*}image/{*}loc")).text, references)
    else:
        require(not images and not entry.findall("{*}image"))
    parser = Blocks(image)
    parser.feed(row["body"])
    parser.close()
    require(not parser.stack and not parser.icon)
    require(parser.events.count(["image", ""]) == int(image is not None))
    require(parser.events.count(["contact", ""]) == int(path == "/contact/"))
    contents = {
        "title": title,
        "meta": meta,
        "events": parser.events,
        "image": image,
        "consent": consent(article) if path == "/contact/" else "",
    }
    return {
        "id": row["id"],
        "path": path,
        "published": row["published"],
        "modified": row["modified"],
        "image": indexed,
        "references": sorted(references),
        "contents": contents,
    }


def location():
    entry = one(list(ET.parse(SAVED / "local-sitemap.xml").getroot()))
    require(entry.findtext("{*}loc") == ORIGIN + "/locations.kml")
    raw = (SAVED / "loc.body").read_bytes()
    style = b'<?xml-stylesheet type="text/xsl" href="//econmingle.com/main-sitemap.xsl"?>'
    require(len(raw) < 16384 and raw.count(style) == 1)
    require(not re.search(rb"<!(?!--|\[CDATA\[)|<\?(?!xml )", raw.replace(style, b"")))
    root = ET.fromstring(raw)
    ns = "{http://www.opengis.net/kml/2.2}"
    atom = "{http://www.w3.org/2005/Atom}link"
    tags = [
        "kml",
        "Document",
        "name",
        "open",
        "Folder",
        "link",
        "Placemark",
        "name",
        "description",
        "address",
        "phoneNumber",
        "link",
        "LookAt",
        "latitude",
        "longitude",
        "altitude",
        "range",
        "tilt",
        "Point",
        "coordinates",
    ]
    require([n.tag for n in root.iter()] == [atom if t == "link" else ns + t for t in tags])
    for node in root.iter():
        if node.tag == atom:
            require(set(node.attrib) == {"href"} and node.get("href").rstrip("/") == ORIGIN)
        else:
            require(not node.attrib)
        require("<" not in (node.text or ""))
    return {"kml": raw.decode("utf-8"), "modified": entry.findtext("{*}lastmod")}


def extract():
    entries = list(ET.parse(SAVED / "page-sitemap.xml").getroot())
    addresses = {x.findtext("{*}loc").removeprefix(ORIGIN): x for x in entries}
    require(set(addresses) == {"/", *PAGES} and len(entries) == len(addresses))
    rows = json.loads((ARCHIVE / "confirmed-pages.json").read_text())
    require({p["path"] for p in rows} == set(PAGES) and len(rows) == len(PAGES))
    pages = [page_row(row, addresses) for row in rows]
    require(
        datetime.fromisoformat(addresses["/"].findtext("{*}lastmod"))
        == max(datetime.fromisoformat(p["modified"]) for p in pages)
    )
    return {"pages": pages, "location": location()}


def install(target):
    payload = extract()
    print("Six archived pages, metadata, form consent, image and one location match both saved maps")
    if target:
        count = apply(target, "info.sql", [payload])
        stored = json.loads(target.sql("SELECT jsonb_object_agg(path,contents) FROM info_pages"))
        require(stored == {p["path"]: p["contents"] for p in payload["pages"]})
        require(
            target.sql("SELECT encode(convert_to(kml,'UTF8'),'hex') FROM info_location")
            == payload["location"]["kml"].encode().hex()
        )
        print(f"Inserted {count} records on private destination. Readback verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["disposable", "vultr"])
    args = parser.parse_args()
    try:
        install(Target(args.target) if args.target else None)
    except Exception:
        sys.exit("Unable to reconcile information pages. No activation.")
