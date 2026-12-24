"""Prepare insert-only additions on top of the frozen combined archive. No destination writes."""

import argparse
import json
import re
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import unescape
from xml.etree import ElementTree as ET

from catalog import encode_route, lookup, open_catalog
from increment_evidence import additions, uploads, verify_discussions
from ingest import wire_name
from press import package
from publication import ARCHIVE, ORIGIN, check_post, digest, media_rows, require
from search_reference import FIELDS, Text, identity, picture, retained
from snapshot_diff import STAMP, audit, date, distinct, index, local, rows, valid_id
from target import TransferError, checked_catalog

SM = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
IMAGE = "{http://www.google.com/schemas/sitemap-image/1.1}"
NEWS = "{http://www.google.com/schemas/sitemap-news/0.9}"


def load(path):
    return json.loads(local(path).read_bytes(), object_pairs_hook=distinct)


def confirm(changes, current, public, replayed, threads):
    require(
        changes.keys() == {"added"} and 0 < len(changes["added"]) <= 500,
        "Only new public articles can be replayed",
    )
    additions = set(changes["added"])
    exported = []
    for p in public:
        fields = {k: v for k, v in p.items() if k != "body"}
        require(digest(p["body"]) == fields["sha"], "Changed source")
        exported.append(fields)
    metadata = index(exported)
    require(
        metadata.keys() == additions and all(current.get(k) == v for k, v in metadata.items()),
        "Public capture changed during export",
    )
    articles = {}
    for p in replayed:
        check_post(p)
        key = p["id"]
        require(key in additions and key not in articles, "Unexpected normalized article")
        old = metadata[key]
        require(
            all(p[k] == old[k] for k in ["path", "guid", "published", "modified"])
            and p["hash"] == old["sha"],
            "Changed article or transformed content needs separate review",
        )
        d = p["doc"]

        def terms(kind, field):
            return sorted(unescape(t[field]) for t in old["terms"] if t["kind"] == kind)

        require(
            d["author"] == old["author"]
            and d["title"] == unescape(old["title"])
            and sorted(d["tags"]) == terms("post_tag", "name")
            and sorted(d["categories"]) == terms("category", "slug")
            and valid_id(d["featured"])
            and str(d["featured"]) == old["meta"].get("_thumbnail_id"),
            "Changed title, byline, taxonomy or featured attachment",
        )
        articles[key] = p
    require(articles.keys() == additions, "Missing normalized articles")
    comments = {}
    for row in threads:
        n = row["article"]
        require(
            valid_id(n)
            and n in additions
            and n not in comments
            and row.keys() == {"article", "total", "state"}
            and row["state"] in ("open", "closed")
            and type(row["total"]) is int
            and row["total"] == current[n]["comments"] == 0,
            "Missing or changed thread. Reconcile approved comments separately.",
        )
        comments[n] = dict(article=n, total=0, open=row["state"] == "open", items=[])
    require(comments.keys() == additions, "Missing discussion setting")
    return articles, list(comments.values())


def route_key(path):
    return encode_route(wire_name(path))[0].hex()


def routes(posts, assets):
    needed = set()
    links = {}

    def collect(path):
        key = route_key(path)
        require(links.setdefault(key, path) == path, "Ambiguous upload path")

    for p in posts:
        needed.add(p["doc"]["featured"])
        for b in p["doc"]["blocks"]:
            if b["kind"] == "image":
                needed.add(b["asset"])
                collect(b["variant"])
        if sharing := p.get("reference", {}).get("picture"):
            collect(sharing["wire"])
        for image in p.get("images", []):
            collect(image)
    require({a["id"] for a in assets} == needed and len(assets) == len(needed), "Wrong attachment set")
    for a in assets:
        collect(a["path"])
        collect(a["thumb"])
    return links


def read_map(payload):
    require(
        len(payload) <= 52_428_800 and b"<!DOCTYPE" not in payload and b"\x00" not in payload,
        "Unsupported XML input",
    )
    root = ET.fromstring(payload.decode("utf-8"))
    require(root.tag == SM + "urlset" and len(root) <= 50000, "Wrong XML listing")
    entries = {}
    for row in root:
        url = row.findtext(SM + "loc")
        require(
            row.tag == SM + "url"
            and len(row.findall(SM + "loc")) == 1
            and url
            and url.startswith(ORIGIN + "/")
            and url not in entries,
            "Repeated or external URL",
        )
        entries[url] = row
    return entries


def pair(post, maps, news, now):
    url = ORIGIN + post["path"]
    require(url in maps, "New article missing from public sitemap")
    item = maps[url]
    pub = datetime.fromisoformat(post["published"])
    changed = max(pub, datetime.fromisoformat(post["modified"]))
    require(
        pub <= now
        and len(item.findall(SM + "lastmod")) == 1
        and datetime.fromisoformat(item.findtext(SM + "lastmod")) == changed,
        "Incorrect article date",
    )
    require((url in news) == (now - timedelta(hours=48) < pub), "Stale news window")
    if url in news:
        meta = news[url].findall(NEWS + "news")
        require(
            len(meta) == 1
            and len(meta[0].findall(NEWS + "publication_date")) == 1
            and datetime.fromisoformat(meta[0].findtext(NEWS + "publication_date")) == pub
            and meta[0].findtext(NEWS + "title") == post["doc"]["title"],
            "News entry differs",
        )
    images = []
    for node in item.findall(IMAGE + "image"):
        path = node.findtext(IMAGE + "loc")
        require(
            len(node.findall(IMAGE + "loc")) == 1 and path and path.startswith(ORIGIN + "/"),
            "Non-local sitemap image",
        )
        images.append(path.removeprefix(ORIGIN))
    require(0 < len(images) <= 1000, "Missing or excessive sitemap images")
    return dict(
        id=post["id"],
        path=post["path"],
        digest=post["hash"],
        images=images,
        keys=[route_key(x) for x in images],
    )


def prepare(capture):
    _, changes = audit(capture)
    current = index(rows(ARCHIVE / "refreshed" / f"{capture}.jsonl.gz"))
    folder = ARCHIVE / "increments" / capture
    if "comments" in changes or additions(folder):
        verified = verify_discussions(folder, current)
        require(set(changes.pop("comments", [])) == set(verified), "Different discussion ownership")
    report = load(folder / "result.json")
    require(
        not report["failures"]
        and not report["changed"]
        and not report["missingFeature"]
        and report["articles"] == len(changes.get("added", ())),
        "Inspect transformation report",
    )
    local(folder / "confirmed-attachments.jsonl.gz")
    posts, comments = confirm(
        changes,
        current,
        load(folder / "published-delta.json"),
        rows(folder / "posts.jsonl.gz"),
        load(folder / "changes.json"),
    )
    return folder, posts, comments


def archived_description(post, text):
    """Keep a verified automatic snippet if a whole extra word fits exactly at 160.

    The legacy renderer could drop that last word. Never edit a saved revision
    or assume this for descriptions not proven by the archived public head.
    """
    doc = post["doc"]
    if (
        post["searchReview"]
        or doc.get("seoDescription")
        or doc.get("excerpt")
        or not 120 <= len(text) < 159
        or text != " ".join(text.split())
        or not retained(text, doc["blocks"])
    ):
        return None
    for block in doc["blocks"]:
        if block.get("kind") != "paragraph":
            continue
        line = " ".join("".join(Text(block["html"]).parts).split())
        if (
            len(line) > 161
            and line.startswith(text + " ")
            and line[160] == " "
            and " " not in line[len(text) + 1 : 160]
        ):
            return text
    return None


def reference_for(p, head, photos):
    identity(p, head)
    featured = p["doc"]["featured"]
    share = picture(head, photos[featured], featured)
    defaults = {}
    if previous := archived_description(p, head["description"]):
        defaults["seoDescription"] = previous
    if not share and not defaults:
        return None
    fields = {k: head.get(k) for k in FIELDS}
    proof = sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return dict(
        article=p["id"],
        path=p["path"],
        source=p["hash"],
        proof=proof,
        defaults=defaults,
        review=False,
        picture=share,
    )


def verify_sharing(posts, extras):
    pictures = [p["reference"]["picture"] for p in posts if p.get("reference", {}).get("picture")]
    if not pictures:
        return
    more = {r.fingerprint: r for r in extras}
    with closing(open_catalog(checked_catalog()[0])) as db:
        for pic in pictures:
            if pic["key"] in more:
                record = more[pic["key"]]
                require(
                    record.action == "keep" and record.path == pic["wire"], "Unexpected sharing image"
                )
                owners = record.owners
            else:
                item = lookup(db, bytes.fromhex(pic["key"]))
                require(
                    item and item["proposal"] == "keep" and item["bytes"] > 0,
                    "Unavailable sharing image",
                )
                owners = json.loads(item["owners"])
            require(
                any(
                    n == pic["featured"]
                    and kind != "original"
                    and not kind.startswith("webp:")
                    and [w, h] == [pic["width"], pic["height"]]
                    for n, kind, w, h in owners
                ),
                "Different featured photo or size. Review sharing image.",
            )


def proofs(folder, stamp, posts, media):
    date(stamp, STAMP)
    require(stamp >= folder.name, "Stale evidence directory")
    root = folder / stamp
    now = datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)
    maps = {}
    for xml in sorted(root.glob("post-sitemap*.xml")):
        require(re.fullmatch(r"post-sitemap[1-9][0-9]*\.xml", xml.name), "Unexpected sitemap")
        batch = read_map(local(xml).read_bytes())
        require(not maps.keys() & batch.keys(), "Duplicate article across shards")
        maps.update(batch)
    news = read_map(local(root / "news-sitemap.xml").read_bytes())
    items = []
    photos = {m["id"]: m for m in media}
    for key, p in posts.items():
        head, _ = load(root / ("head.json" if len(posts) == 1 else f"head-{key}.json"))
        record = package(p, pair(p, maps, news, now), {})
        if reference := reference_for(p, head, photos):
            record["reference"] = reference
        items.append(record)
    return items


def inspect(capture, proof=None):
    folder, posts, comments = prepare(capture)
    extra = uploads(folder)
    media = list(media_rows((folder,), extras=extra).values())
    selected = proofs(folder, proof, posts, media) if proof else list(posts.values())
    verify_sharing(selected, extra)
    links = routes(selected, media)
    return selected, comments, media, links


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture")
    parser.add_argument("--proof", help="Saved UTC public page + news and post sitemap sample")
    args = parser.parse_args()
    stories, threads, media, links = inspect(args.capture, args.proof)
    print(
        "Verified",
        len(stories),
        "additions,",
        len(threads),
        "empty threads,",
        len(media),
        "attachments,",
        len(links),
        "media paths.",
        "Page and sitemap identities verified." if args.proof else "Publication proof pending.",
    )


if __name__ == "__main__":
    try:
        main()
    except (TransferError, KeyError, OSError, ValueError, TypeError, ET.ParseError) as exc:
        sys.exit(
            str(exc) if isinstance(exc, TransferError) else "Invalid or incomplete incremental evidence"
        )
