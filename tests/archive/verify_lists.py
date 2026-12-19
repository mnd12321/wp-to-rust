"""Exercise every listing through private HTTP using an independent live-version inventory.
No public URL, arbitrary SQL, editor data or non-loopback request is accepted.
"""

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from http.client import HTTPConnection
from pathlib import Path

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


def inventory():
    tags = {}
    byline = {}
    lists = defaultdict(list)
    epoch = None
    for raw in sql(SQL).splitlines():
        code, *a = json.loads(raw)
        if code == "start":
            epoch = str(a[0])
        if code == "byline":
            byline[a[0]] = a[1]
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
    return epoch, lists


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


def inside(sample, rate):
    require(
        os.uname().nodename.split(".")[0] == "econ-rust"
        and Path.cwd().parent == Path("/opt/econ-rust/releases"),
        "wrong machine",
    )
    require(
        Path("/opt/econ-rust/.dev-identity").read_text().strip() == "econ-rust-private-v1",
        "wrong target",
    )
    epoch, lists = inventory()
    queue = list(cases(lists, sample))
    print("Collections", dict(Counter(mode for mode, _ in lists)), "requests", len(queue), flush=True)
    done = Counter()
    total = 0
    start = time.monotonic()
    ticket = start
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for pos in range(0, len(queue), rate):
            # Limit the total number outstanding as well as issue rate.
            pending = []
            for c in queue[pos : pos + rate]:
                remaining = ticket - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                pending.append(pool.submit(visit, c))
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
                    "Progress",
                    sum(done.values()),
                    "seconds",
                    round(time.monotonic() - start),
                    flush=True,
                )
    require(all(done[key, False] == done[key, True] for key, _ in lists), "unpaired pages")
    require(Path("/opt/econ-rust/current").resolve() == Path.cwd(), "build changed")
    require(
        sql("BEGIN READ ONLY; SELECT epoch FROM reader_freshness; COMMIT;") == epoch, "inventory changed"
    )
    print(
        "Paired pages",
        dict((key, n) for (key, amp), n in done.items() if not amp),
        "cards",
        total,
        "seconds",
        round(time.monotonic() - start),
    )
    print("Private listing membership, sharing totals, RSS links, canonical, AMP and page links OK")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rate", type=int, default=25, choices=range(4, 41))
    p.add_argument("--sample", action="store_true")
    p.add_argument("--target", required=True, choices=["vultr", "inside"])
    args = p.parse_args()
    if args.target == "inside":
        inside(args.sample, args.rate)
        return
    f = Path(__file__).resolve()
    sys.path.insert(0, str(f.parents[2] / "tools/transfer"))
    from target import private_argv

    runner = (
        "cd current\nexec python3 -IBu - --target inside --rate "
        + str(args.rate)
        + (" --sample" if args.sample else "")
    )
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
