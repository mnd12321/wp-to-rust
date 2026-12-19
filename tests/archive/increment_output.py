"""Validate incremental SSR / AMP and time-dependent XML on the isolated reader copy."""

import json
import sys
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from compare_stories import baseline, differences
from parity import FACT_KEYS, valid
from search import ORIGIN
from story_facts import stamp
from verify_public import BASE, inspect
from verify_release import extract, verify_tags

sys.path.insert(0, str(BASE / "tests/dev"))
from increment import load, pair, read_map
from publication import read_lines, require
from publisher import identity

INDEX = "/sitemap_index.xml"
NEWS = "/news-sitemap.xml"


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


def listings(sql, get, articles):
    # Use the new DB for position, not a guessed sort order from the upload date.
    ids = ",".join(str(i) for i in articles)
    numbers = sql(f"""SELECT DISTINCT n FROM (SELECT id,
      (row_number() OVER(ORDER BY sort_time DESC,id DESC)-1)/201+1 AS n FROM sitemap_entries) q
       WHERE id IN ({ids}) ORDER BY n""")
    shards = [f"/post-sitemap{int(n)}.xml" for n in numbers.splitlines()]
    require(shards, "No incremental sitemap")
    paths = [INDEX, NEWS, *shards, "/feed/", "/feed/atom/", "/feed/csfeed/"]
    now = datetime.now(timezone.utc)
    data = get([{"path": p} for p in paths] + [{"path": "/"}])
    home = successful(data.pop())
    raw = {p: successful(r).encode() for p, r in zip(paths, data, strict=True)}
    tree = ET.fromstring(raw[INDEX])
    names = [node.findtext("{*}loc") for node in tree]
    require(
        len(set(names)) == len(names) and all(ORIGIN + p in names for p in [NEWS, *shards]),
        "Missing indexed child",
    )
    articles_by_url = {}
    for p in shards:
        items = read_map(raw[p])
        require(not (items.keys() & articles_by_url.keys()), "Duplicate sitemap entry")
        articles_by_url.update(items)
    news = read_map(raw[NEWS])
    feeds = [ET.fromstring(raw[p]) for p in paths[-3:]]
    for i, p in articles.items():
        record = pair(p, articles_by_url, news, now)
        require(record["images"] == p["images"], "Imported sitemap images changed")
    latest = sql("SELECT path FROM published ORDER BY published_at DESC,id DESC LIMIT 1")
    if latest in {p["path"] for p in articles.values()}:
        require(f'href="{latest}"' in home, "Homepage missing newest item")
        rss = feeds[0].findtext("{*}channel/{*}item/{*}link")
        atom = feeds[1].find("{*}entry/{*}link[@rel='alternate']")
        require(
            rss == ORIGIN + latest
            and atom is not None
            and atom.get("href") == rss
            and latest.encode() in raw[paths[-1]],
            "Feed missing newest item",
        )
    validators = [
        {"path": p, "validator": r["headers"]["etag"]} for p, r in zip(paths, data, strict=True)
    ]
    checks = get(validators + [dict(path=p, head=True) for p in paths])
    for i, row in enumerate(checks):
        old = validators[i % len(paths)]
        require(
            not successful(row, 304 if i < len(paths) else 200)
            and row["headers"]["etag"] == old["validator"],
            "XML validator changed",
        )
    print(
        "Homepage, sitemap index, news, post shards",
        len(shards),
        "RSS, Atom, partner and validators OK",
        flush=True,
    )


def check_pages(sql, get, packets, media, folder, proof, validate):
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
    listings(sql, get, {p["id"]: p for p in packets})
