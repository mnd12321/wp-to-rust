"""Exercise every listing through private HTTP using an independent live-version inventory.
No public URL, arbitrary SQL, editor data or non-loopback request is accepted.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPConnection
from pathlib import Path
from xml.etree import ElementTree as XML

BASE = "https://econmingle.com"
OWNER = threading.local()
CARDS = re.compile(rb'<a class="card \w+" href="([^"]+)" data-story="([0-9]+)">')
FEED = re.compile(rb'<link rel="alternate" type="application/rss\+xml" href="([^"]+)"')
HEAD = re.compile(rb'<link rel="(canonical|amphtml|next|prev)" href="([^"]+)">')
ANCHOR = re.compile(rb'<a href="([^"]+)" rel="(next|prev)">')
SQL = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout='45s';
SELECT json_build_array('start', epoch) FROM reader_freshness;
SELECT json_build_array('tag',lower(name),slug) FROM reader_tags;
SELECT json_build_array('byline',byline,path) FROM reader_authors;
SELECT json_build_array('item',p.id,p.path,p.doc->>'author',p.doc->>'category',p.doc->'categories',
  ARRAY(SELECT lower(t) FROM jsonb_array_elements_text(p.doc->'tags') t),
  to_char(p.published_at AT TIME ZONE 'Asia/Seoul','YYYY/MM/DD'))
FROM published p ORDER BY p.published_at DESC,p.id DESC;
COMMIT;
"""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sql(stmt):
    proc = subprocess.run(
        ["site/ops/psql.sh", "-qAt"], input=stmt, text=True, capture_output=True, timeout=70
    )
    require(proc.returncode == 0, "inventory")
    return proc.stdout.strip()


FEED_SQL = """
SELECT json_build_array('delivery',p.id,p.path,p.doc->>'author',p.doc->>'title',
    floor(extract(epoch from p.published_at))::bigint,coalesce(c.total,0),coalesce(r.mode='remove',false))
FROM published p
LEFT JOIN (SELECT article_id,count(*) AS total FROM visible_comments GROUP BY article_id) c ON c.article_id=p.id
LEFT JOIN feed_rules r ON p.id=r.article_id;
"""


def inventory(feeds=False):
    ledger = {}
    tags = {}
    byline = {}
    lists = defaultdict(list)
    epoch = None
    statement = SQL.replace("COMMIT;", FEED_SQL + "COMMIT;") if feeds else SQL
    for raw in sql(statement).splitlines():
        code, *a = json.loads(raw)
        if code == "start":
            epoch = str(a[0])
        if code == "byline":
            byline[a[0]] = a[1]
        if code == "delivery":
            ident, path, name, title, stamp, count, removed = a
            key = str(ident).encode()
            require(key not in ledger, "duplicate post")
            ledger[key] = None if removed else (str(ident), path, name, title, stamp, count)
        if code == "tag":
            require(a[0] not in tags, "duplicate tag")
            tags[a[0]] = "/tag/" + a[1] + "/"
        if code == "item":
            ident, path, name, primary, categories, subjects, date = a
            routes = {("home", "/"), ("author", byline[name])}
            routes.update(("category", "/category/" + c + "/") for c in {primary, *(categories or [])})
            routes.update(("tag", tags[t]) for t in subjects)
            routes.update(("date", "/" + date[:n] + "/") for n in [4, 7, 10])
            for key in routes:
                lists[key].append((path.encode("ascii"), str(ident).encode()))
    require(epoch and len(lists["home", "/"]) > 0, "empty snapshot")
    require(set(tags.values()) == {k for mode, k in lists if mode == "tag"}, "unlinked tags")
    require(set(byline.values()) == {k for mode, k in lists if mode == "author"}, "unlinked bylines")
    if feeds:
        require(ledger.keys() == {k for _, k in lists["home", "/"]}, "inconsistent feed snapshot")
    return epoch, lists, ledger


def page_url(base, number):
    return base if number == 1 else base + "page/" + str(number) + "/"


def cases(lists, sample):
    groups = defaultdict(list)
    for pair, items in sorted(lists.items()):
        groups[pair[0]].append((pair[1], items))
    for mode, group in groups.items():
        if sample:
            group = sorted(group, key=lambda it: (-len(it[1]), it[0]))
            group = group[:4] + group[4 :: max(1, len(group) // 8)]
        for base, items in group:
            require(re.fullmatch(r"/(?:[a-zA-Z0-9._%/-]+/)?", base) and "//" not in base, "invalid base")
            end = (len(items) + 9) // 10
            pages = sorted({1, (end + 1) // 2, end}) if sample else range(1, end + 1)
            for n in pages:
                path = page_url(base, n)
                links = {}
                if n > 1:
                    links[b"prev"] = page_url(base, n - 1)
                if n < end:
                    links[b"next"] = page_url(base, n + 1)
                for amp in [False, True]:
                    yield (mode, path, items[(n - 1) * 10 : n * 10], links, amp, base, len(items))


def feed_cases(lists, ledger, sample):
    groups = defaultdict(list)
    for (mode, base), items in sorted(lists.items()):
        if mode in {"tag", "category", "author"}:
            groups[mode].append((base, items))
    for mode, group in groups.items():
        if sample:
            group.sort(key=lambda it: (-len(it[1]), it[0]))
            group = group[:5] + group[5 :: max(1, len(group) // 10)]
        for base, items in group:
            require(
                re.fullmatch(r"/(?:tag|category|author)/[a-zA-Z0-9._%~-]+/", base), "invalid collection"
            )
            expected = []
            for path, ident in items:
                row = ledger[ident]
                if row is not None:
                    require(row[1] == path.decode("ascii"), "feed path disagrees with the inventory")
                    expected.append(row)
                    if len(expected) == 50:
                        break
            for atom in [False, True]:
                yield mode, base + ("feed/atom/" if atom else "feed/"), expected, atom


def syndicated_title(raw):
    # Article rendering trims only the ends. Syndicated titles also use curly
    # quotes and ellipses. Preserve all other whitespace and punctuation.
    title = raw.strip().replace("...", "…")
    title = re.sub(r"""(^|[\s(\[{—–])(["'])""", lambda m: m[1] + ("‘" if m[2] == "'" else "“"), title)
    title = title.translate(str.maketrans({'"': "”", "'": "’"}))
    # Only map forbidden characters on the expected side. The feed bytes
    # must be parsed unchanged, including HTML encoded inside CDATA.
    return (
        re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", " ", title)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


def verify_feed(data, path, atom, expected):
    """The same post ledger drives RSS and Atom. Preserve spelling of encoded slugs."""
    doc = XML.fromstring(data)
    ns = "{http://www.w3.org/2005/Atom}"
    if atom:
        require(doc.tag == ns + "feed" and doc.findtext(ns + "id") == BASE + path, "atom-id")
        channel = doc
    else:
        require(
            doc.tag == "rss" and doc.get("version") == "2.0" and len(doc.findall("channel")) == 1,
            "rss-root",
        )
        channel = doc.find("channel")
    require(
        channel.findtext("{*}title")
        and [n.get("href") for n in channel.findall(ns + "link[@rel='self']")] == [BASE + path],
        "self",
    )
    items = channel.findall(ns + "entry" if atom else "item")
    require(len(items) == len(expected), "membership")
    for row, (number, route, author, title, stamp, count) in zip(items, expected, strict=True):
        if atom:
            ident = row.findtext(ns + "id")
            links = [n.get("href") for n in row.findall(ns + "link[@rel='alternate']")]
            published = datetime.fromisoformat(row.findtext(ns + "published"))
            byline = row.findtext(ns + "author/" + ns + "name")
            replies = row.findtext("{http://purl.org/syndication/thread/1.0}total")
            body = row.findtext(ns + "content")
        else:
            ident = row.findtext("guid")
            require(row.find("guid").get("isPermaLink") == "false", "guid")
            links = [n.text for n in row.findall("link")]
            published = parsedate_to_datetime(row.findtext("pubDate"))
            byline = row.findtext("{http://purl.org/dc/elements/1.1/}creator")
            replies = row.findtext("{http://purl.org/rss/1.0/modules/slash/}comments")
            body = row.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
        require(ident == f"{BASE}/?p={number}" and links == [BASE + route], "identity")
        require(published.tzinfo and published.timestamp() == stamp, "published")
        require(byline == author.strip() and replies == str(count), "author-comments")
        require(row.findtext("{*}title") == syndicated_title(title), "headline")
        require(body and body.strip(), "content")


def feed_problem(e):
    # Do not leak content, network errors or full URLs into logs.
    if isinstance(e, XML.ParseError):
        line, column = e.position
        return f"xml-{e.code}-{line}-{column}"
    reason = str(e)
    if reason not in {
        "atom-id",
        "rss-root",
        "self",
        "membership",
        "guid",
        "identity",
        "published",
        "author-comments",
        "headline",
        "content",
        "mime",
        "privacy",
        "size",
    } and not re.fullmatch(r"HTTP-[0-9]{3}", reason):
        reason = (
            "invalid-data" if isinstance(e, (ValueError, TypeError, AttributeError)) else "transport"
        )
    return reason


def visit_feed(case):
    mode, path, expected, atom = case
    if not hasattr(OWNER, "client"):
        OWNER.client = HTTPConnection("127.0.0.1", 4280, timeout=12)
    client = OWNER.client
    try:
        client.request("GET", path)
        res = client.getresponse()
        require(res.status == 200, "HTTP-" + str(res.status))
        mime = "application/atom+xml" if atom else "application/rss+xml"
        require(res.getheader("content-type", "").split(";")[0] == mime, "mime")
        require(
            "noindex" in res.getheader("x-robots-tag", "")
            and "no-store" in res.getheader("cache-control", ""),
            "privacy",
        )
        data = res.read(16_000_001)
        require(len(data) <= 16_000_000, "size")
        verify_feed(data, path, atom, expected)
        return mode, atom, len(expected)
    except Exception as e:
        client.close()
        reason = feed_problem(e)
        raise RuntimeError(mode + " " + ("atom " if atom else "rss ") + reason) from None


def visit(case):
    mode, path, expected, links, amp, base, total = case
    if not hasattr(OWNER, "client"):
        OWNER.client = HTTPConnection("127.0.0.1", 4280, timeout=12)
    client = OWNER.client
    dest = path + ("?amp=1" if amp else "")
    try:
        client.request("GET", dest)
        res = client.getresponse()
        html = res.read(2_000_001)
        require(res.status == 200 and len(html) <= 2_000_000, "HTTP-" + str(res.status))
        require(
            "noindex" in res.getheader("x-robots-tag", "")
            and "no-store" in res.getheader("cache-control", ""),
            "privacy",
        )
        require(CARDS.findall(html) == expected, "article-order")
        require(html.count(b"<title>") == 1 and html.count(b"</title>") == 1, "title")
        head = html.partition(b"</head>")[0]
        require(head.count(b'<meta name="theme-color" content="#0b2536">') == 1, "theme-color")
        require(head.count(b'<meta name="twitter:site" content="@econmingle">') == 1, "twitter-site")
        for attr in [b'name="twitter:title"', b'property="og:title"', b'property="og:url"']:
            require(head.count(attr) == 1, "sharing-title-url")
        feeds = [BASE + "/feed/", BASE + "/comments/feed/"]
        if mode in {"category", "tag", "author"}:
            feeds.append(BASE + base + "feed/")
            field = 2 if mode == "author" else 1
            require(
                head.count(f'<meta name="twitter:data{field}" content="{total}">'.encode()) == 1,
                "sharing-count",
            )
        else:
            require(b'name="twitter:data' not in head, "sharing-count")
        require(sorted(FEED.findall(head)) == sorted(x.encode() for x in feeds), "rss")
        expect = {k: (BASE + value).encode() for k, value in links.items()}
        if not amp:
            expect[b"amphtml"] = (BASE + dest + "?amp=1").encode()
        if amp or path == "/" or mode == "author":
            expect[b"canonical"] = (BASE + path).encode()
        require(sorted(HEAD.findall(html)) == sorted(expect.items()), "metadata")
        require(
            sorted(ANCHOR.findall(html)) == sorted((v.encode(), rel) for rel, v in links.items()),
            "pagination",
        )
        return mode, amp, len(expected)
    except Exception as e:
        client.close()
        message = e.args[0] if type(e) is ValueError and e.args else "transport"
        if message not in {
            "privacy",
            "theme-color",
            "twitter-site",
            "sharing-title-url",
            "sharing-count",
            "rss",
            "article-order",
            "title",
            "metadata",
            "pagination",
        } and not re.fullmatch(r"HTTP-[0-9]{3}", str(message)):
            message = "transport"
        raise RuntimeError(mode + " " + ("amp " if amp else "ordinary ") + str(message)) from None


def inventory_digest(release, epoch, code, feeds, queue):
    # Cases have a fixed field order and contain only strings, bytes,
    # numbers, lists, tuples and ordered prev/next links. Never persist them.
    stamp = hashlib.sha256()
    for value in (release, epoch, code, "feeds" if feeds else "pages"):
        stamp.update(value.encode("ascii") + b"\0")
    for case in queue:
        stamp.update(repr(case).encode("utf-8") + b"\0")
    return stamp.hexdigest()


def progress_token(marker, n):
    return str(n) + ":" + hashlib.sha256(f"{marker}:{n}".encode("ascii")).hexdigest()


def completed_prefix(prior, marker, queue, feeds):
    done = Counter()
    if prior is None:
        return 0, done, 0
    require(re.fullmatch(r"[1-9][0-9]{0,8}:[0-9a-f]{64}", prior), "Invalid progress marker")
    n = int(prior.split(":", 1)[0])
    if n >= len(queue) or prior != progress_token(marker, n):
        return 0, done, 0
    total = 0
    for case in queue[:n]:
        done[case[0], case[3 if feeds else 4]] += 1
        total += len(case[2])
    return n, done, total


def release_id():
    here = Path.cwd()
    require(Path("/opt/econ-rust/current").resolve() == here, "build changed")
    build = subprocess.run(
        ["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--build-id"],
        capture_output=True,
        timeout=20,
        check=True,
        text=True,
    ).stdout.strip()
    require(
        re.fullmatch(r"[0-9a-f]{64}", build) and here.name.startswith(build[:12] + "."), "wrong build"
    )
    return here.name + "/" + build


SUCCESS = "Private collection check complete "


def check_batches(queue, offset, done, total, marker, rate, worker):
    start = time.monotonic()
    ticket = start
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for pos in range(offset, len(queue), rate):
            # Limit the total number outstanding as well as issue rate.
            pending = []
            for c in queue[pos : pos + rate]:
                remaining = ticket - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                pending.append(pool.submit(worker, c))
                ticket = max(time.monotonic(), ticket) + 1 / rate
            for index, future in enumerate(pending):
                try:
                    mode, amp, count = future.result()
                except RuntimeError as e:
                    print("Mismatch at index", pos + index, str(e), flush=True)
                    raise
                done[mode, amp] += 1
                total += count
            if pos // 1000 != (pos + len(pending)) // 1000:
                print(
                    "Checked",
                    sum(done.values()),
                    "seconds",
                    round(time.monotonic() - start),
                    flush=True,
                )
                finished = pos + len(pending)
                if marker and finished < len(queue):
                    print("Progress", progress_token(marker, finished), flush=True)
    require(sum(done.values()) == len(queue), "incomplete proof")
    return done, total


def inside(sample, rate, feeds=False, code=None, prior=None):
    require(
        os.uname().nodename.split(".")[0] == "econ-rust"
        and Path.cwd().parent == Path("/opt/econ-rust/releases"),
        "wrong machine",
    )
    require(
        Path("/opt/econ-rust/.dev-identity").read_text().strip() == "econ-rust-private-v1",
        "wrong target",
    )
    build = release_id()
    epoch, lists, ledger = inventory(feeds)
    queue = list(feed_cases(lists, ledger, sample) if feeds else cases(lists, sample))
    worker = visit_feed if feeds else visit
    require(queue, "empty request plan")
    print("Collections", dict(Counter(mode for mode, _ in lists)), "requests", len(queue), flush=True)
    marker = inventory_digest(build, epoch, code, feeds, queue) if code else None
    offset, done, total = completed_prefix(prior, marker, queue, feeds)
    if marker:
        print("Verified prior partial requests", offset, flush=True)
    start = time.monotonic()
    done, total = check_batches(queue, offset, done, total, marker, rate, worker)
    for mode, count in Counter(mode for mode, _ in lists).items():
        if feeds and mode not in {"author", "category", "tag"}:
            continue
        require(done[mode, False] > 0 and done[mode, False] == done[mode, True], "unpaired pages")
        if feeds and not sample:
            require(done[mode, False] == count, "missing subscription")
    require(release_id() == build, "build changed")
    require(
        sql("BEGIN READ ONLY; SELECT epoch FROM reader_freshness; COMMIT;") == epoch, "inventory changed"
    )
    print(
        "Paired RSS and Atom" if feeds else "Paired pages",
        dict((key, n) for (key, amp), n in done.items() if not amp),
        "entries" if feeds else "cards",
        total,
        "seconds",
        round(time.monotonic() - start),
    )
    if feeds:
        print(
            "Collection RSS and Atom membership, identity, publication, author, title, replies and self links OK"
        )
    else:
        print("Private listing membership, sharing totals, RSS links, canonical, AMP and page links OK")
    print(SUCCESS + str(len(queue)), flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rate", type=int, default=25, choices=range(4, 41))
    p.add_argument("--sample", action="store_true")
    p.add_argument("--feeds", action="store_true", help="Check collection RSS and Atom instead of HTML")
    p.add_argument("--target", required=True, choices=["vultr", "inside"])
    p.add_argument("--resume", action="store_true", help="Keep local progress for a full private check")
    p.add_argument("--proof-code", help=argparse.SUPPRESS)
    p.add_argument("--prior", help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.sample and (args.resume or args.proof_code is not None or args.prior is not None):
        p.error("Samples always run from the start")
    if args.target == "inside":
        if (
            args.resume
            or (args.prior is not None and args.proof_code is None)
            or (args.proof_code is not None and not re.fullmatch(r"[a-f0-9]{64}", args.proof_code))
        ):
            p.error("Bad progress options")
        inside(args.sample, args.rate, args.feeds, args.proof_code, args.prior)
        return
    if args.prior is not None or args.proof_code is not None:
        p.error("Use --resume")
    f = Path(__file__).resolve()
    sys.path.insert(0, str(f.parents[2] / "tools/transfer"))
    from target import private_argv

    runner = (
        "cd current\nexec python3 -IBu - --target inside --rate "
        + str(args.rate)
        + (" --sample" if args.sample else "")
        + (" --feeds" if args.feeds else "")
    )
    if args.resume:
        sys.path.insert(0, str(f.parent))
        from proof_progress import continued_readback

        kind = "subscriptions" if args.feeds else "pages"
        folder = f.parents[2] / ".local/dev" / (kind + "-proof")
        continued_readback(
            lambda flags: private_argv(runner + flags), f.read_bytes(), folder, kind, SUCCESS
        )
        return
    require(
        subprocess.run(private_argv(runner), input=f.read_bytes(), cwd=f.parents[2]).returncode == 0,
        "check failed",
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = exc.__traceback__
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        sys.exit(f"Private listing check stopped near line {tb.tb_lineno}. Input suppressed.")
