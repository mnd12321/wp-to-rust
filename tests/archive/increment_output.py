"""Validate incremental SSR / AMP and time-dependent XML on the isolated reader copy."""

import hashlib
import json
import sys
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from additions import feed_folder, merge_maps
from compare_stories import baseline, differences
from parity import FACT_KEYS, valid
from search import ORIGIN
from story_facts import stamp
from verify_public import BASE, inspect
from verify_release import extract, verify_tags

sys.path.insert(0, str(BASE / "tests/dev"))
from increment import load
from publication import combined_maps, posts, read_lines, require
from publisher import identity
from snapshot_diff import local

INDEX = "/sitemap_index.xml"


def successful(row, status=200):
    h = row["headers"]
    require(
        row["status"] == status
        and h.get("cloudflare-cdn-cache-control") == "no-store"
        and "set-cookie" not in h
        and "age" not in h,
        "Unexpected candidate status or shared-cache policy",
    )
    return row["text"]


def listings(sql, get, articles, pair, stamp):
    from verify_feeds import compare_feed

    paths = {"/feed/": "feed", "/feed/atom/": "atom", "/feed/csfeed/": "csfeed"}
    if stamp is not None:
        saved_folder = feed_folder(pair, stamp)
        paths.update({"/feed/mdfeed/": "mdfeed", "/category/car/feed/": "car"})
    data = page_set(get, list(paths))
    (home,) = get([dict(path="/")])
    latest = sql("SELECT path FROM published ORDER BY published_at DESC,id DESC LIMIT 1")
    check_first = latest in {p["path"] for p in articles}
    require(not check_first or f'href="{latest}"' in successful(home), "Homepage missing newest item")
    for path, row in data.items():
        name = paths[path]
        body = row["text"].encode()
        feed = ET.fromstring(body)
        if check_first and name in {"feed", "csfeed", "atom"}:
            first = (
                feed.find("{*}entry/{*}link[@rel='alternate']").get("href")
                if name == "atom"
                else feed.findtext("{*}channel/{*}item/{*}link")
            )
            require(first == ORIGIN + latest, "Feed missing newest item")
        if stamp is not None:
            saved = ET.parse(local(saved_folder / (name + ".xml"))).getroot()
            compare_feed(name, saved, body, row["headers"])
    print("Homepage and", len(data), "feeds including HEAD and 304 OK", flush=True)


def page_set(get, paths):
    records = get([{"path": p} for p in paths])
    validators = []
    for p, record in zip(paths, records, strict=True):
        body = successful(record).encode()
        require(
            body
            and len(body) == record["size"]
            and hashlib.sha256(body).hexdigest() == record["sha256"],
            "Corrupt discovery response",
        )
        etag = record["headers"]["etag"]
        require(etag == 'W/"' + record["sha256"] + '"', "Wrong discovery ETag")
        validators.append({"path": p, "validator": etag})
    checks = get(validators + [dict(path=p, head=True) for p in paths])
    require(
        len(checks) == 2 * len(paths) and len(set(paths)) == len(paths),
        "Missing validators or duplicate pages",
    )
    for i, row in enumerate(checks):
        old = validators[i % len(paths)]
        require(
            not successful(row, 304 if i < len(paths) else 200)
            and row["headers"]["etag"] == old["validator"],
            "Discovery response changed during validation",
        )
    return dict(zip(paths, records, strict=True))


def discovery(get, packets):
    from verify_index import news_files, verify_tree
    from verify_sitemaps import compare_news, verify_maps

    source = {p["id"]: p["doc"]["title"] for p in posts()}
    rows = merge_maps(combined_maps(), packets)
    for p in packets:
        require(p["id"] not in source, "Repeated increment")
        source[p["id"]] = p["doc"]["title"]
    at = datetime.now(timezone.utc)
    news = news_files(rows, at)
    paths = [
        INDEX,
        *news,
        "/author-sitemap.xml",
        "/video-sitemap.xml",
        "/page-sitemap.xml",
        "/local-sitemap.xml",
    ]
    paths.extend(f"/post-sitemap{n}.xml" for n in range(1, (len(rows) + 200) // 201 + 1))
    results = page_set(get, paths)
    parsed = {}
    for name, record in results.items():
        require(
            record["headers"]["content-type"].startswith("application/xml")
            and record["size"] <= 52428800,
            "Wrong sitemap size or MIME type",
        )
        parsed[name] = ET.fromstring(record["text"])
    names, totals = verify_tree(rows, lambda path: (parsed[path], at))
    require(set(names) == set(paths[1:]), "Incomplete discovery checks")
    compare_news(rows, source, (node for name in news for node in parsed[name]), at)
    verify_maps(rows, parsed.__getitem__)
    print(len(names), "XML children verified with HEAD and 304", dict(totals), flush=True)


def check_pages(sql, get, packets, media, folder, proof, validate, feeds=None):
    rows = {p["id"]: p for p in read_lines(folder / "posts.jsonl.gz")}
    old = {}
    baseline_rows = []
    for i in rows:
        head, facts = load(folder / proof / ("head.json" if len(rows) == 1 else f"head-{i}.json"))
        require(set("story." + k for k in facts) == FACT_KEYS, "Missing archived graph fields")
        old[i] = head
        baseline_rows.append(
            [
                i,
                "public",
                dict(canonical=stamp(head["canonical"]), title=stamp(head["title"]), facts=facts),
            ]
        )
    original = baseline(baseline_rows, old)
    truth = dict(
        pages={},
        prior={},
        heads=old,
        reference={p["id"]: p["reference"] for p in packets if "reference" in p},
        video=set(),
        counts={i: 0 for i in rows},
        authors=dict(
            map(json.loads, sql("SELECT json_build_array(byline,path) FROM reader_authors").splitlines())
        ),
        publisher=identity()[0],
        photos={m["id"]: (m["path"], m["width"], m["height"]) for m in media},
    )
    settings = extract()
    require(
        json.loads(sql("SELECT profile FROM channel_config WHERE singleton")) == settings,
        "Changed channel IDs",
    )
    fresh = {}
    for i, p in rows.items():
        plain, amp = get([dict(path=p["path"] + suffix) for suffix in ("", "?amp=1")])
        for mode, record in [(False, plain), (True, amp)]:
            text = successful(record)
            verify_tags(text, mode, p["doc"]["author"].strip(), settings)
            _, _, fingerprints = inspect(p, mode, text, truth, release=True)
            require(
                valid(fingerprints) and fresh.setdefault(i, fingerprints) == fingerprints,
                "Different AMP metadata",
            )
        validate(amp["text"])
    delta = differences(fresh, original)
    changed = sorted({f for fields in delta.values() for f in fields})
    require(not changed, "Unexpected article metadata differences: " + ",".join(changed))
    require(rows.keys() == {p["id"] for p in packets}, "Reader proof is incomplete")
    print(
        "New articles",
        len(rows),
        "24 fields, exact bylines, photos, descriptions, analytics, publisher, ad slots, AMP OK",
        flush=True,
    )
    discovery(get, packets)
    listings(sql, get, packets, (folder.name, proof), feeds)
