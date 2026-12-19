"""Local JSON-LD evidence. Compare flat graphs and nested article data without retaining strings."""

import json
import re
import unicodedata
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from urllib.parse import unquote, urlsplit


def stamp(value):
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def words(value):
    if not isinstance(value, str):
        return None
    return " ".join(unicodedata.normalize("NFC", unescape(unescape(value))).split())


def address(value):
    if not isinstance(value, str):
        return None
    parts = urlsplit(value)
    if not parts.path and parts.netloc:
        value = parts._replace(path="/").geturl()
    return unicodedata.normalize("NFC", unquote(value, errors="strict"))


def instant(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else None


def fingerprint(data):
    nodes = []
    for item in data:
        if isinstance(item, dict):
            nodes.extend(v for v in item.get("@graph", [item]) if type(v) is dict)
    articles = [v for v in nodes if v.get("@type") == "NewsArticle"]
    if len(articles) != 1:
        raise ValueError("Expected one news item")
    article = articles[0]
    by_id = {}
    for item in nodes:
        ref = item.get("@id")
        if not isinstance(ref, str):
            continue
        if ref in by_id and item != by_id[ref]:
            raise ValueError("Ambiguous node")
        by_id[ref] = item

    def follow(entry):
        if isinstance(entry, str):
            entry = {"@id": entry}
        if not isinstance(entry, dict):
            return {}
        return {**by_id.get(entry.get("@id"), {}), **entry}

    page = follow(article.get("mainEntityOfPage"))
    author = follow(article.get("author"))
    image = follow(article.get("image"))
    publisher = follow(article.get("publisher"))
    site = follow(page.get("isPartOf"))
    path = follow(page.get("breadcrumb"))
    links = path.get("itemListElement") or []
    keywords = article.get("keywords", [])
    if isinstance(keywords, str):
        keywords = keywords.split(",")
    if not isinstance(keywords, list):
        keywords = []
    terms = sorted(set(words(k) for k in keywords if isinstance(k, str) and words(k)))
    year = re.match(r"^([0-9]{4})\b", str(article.get("copyrightYear", "")))
    fields = {
        "id": address(article.get("@id")),
        "page": address(page.get("@id")),
        "url": address(page.get("url")),
        "published": instant(article.get("datePublished")),
        "modified": instant(article.get("dateModified")),
        "pagePublished": instant(page.get("datePublished")),
        "pageModified": instant(page.get("dateModified")),
        "author": words(author.get("name")),
        "profile": address(author.get("url")),
        "authorId": address(author.get("@id")),
        "photo": address(image.get("url") or image.get("@id")),
        "photoSize": [str(image.get(k)) for k in ["width", "height"]],
        "headline": words(article.get("headline")),
        "name": words(article.get("name")),
        "description": words(article.get("description")),
        "section": words(article.get("articleSection")),
        "publisher": words(publisher.get("name")),
        "company": address(publisher.get("@id")),
        "site": address(site.get("url")),
        "language": article.get("inLanguage"),
        "year": year[1] if year else None,
        "keywords": terms,
        "breadcrumb": address(path.get("@id")),
        "trail": [[b.get("position"), address(follow(b.get("item")).get("@id"))] for b in links],
    }
    return {name: stamp(value) for name, value in fields.items()}
