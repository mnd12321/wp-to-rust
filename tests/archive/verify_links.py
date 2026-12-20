"""Exercise the internal reader links in the combined archive. Never follow an arbitrary Location."""

import argparse
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from additions import capture, options
from aliases import aliases
from verify_public import ORIGIN, Head, Target, article_links, fetch, posts


def verify_links(port, table, history, links):
    with closing(HTTPConnection("127.0.0.1", port, timeout=25)) as client:
        for n, url in links:
            try:
                raw = urlsplit(url)
                assert not raw.netloc and not raw.scheme and not raw.path.startswith("//")
                assert not raw.path.startswith(("/wp-admin", "/api/", "/desk"))
                path = quote(raw.path, safe="/%")
                if path.startswith("/wp-content/uploads/"):
                    assert not raw.query and not raw.fragment
                    client.request("HEAD", path)
                    reply = client.getresponse()
                    reply.read()
                    assert reply.status == 200 and reply.getheader("Content-Type", "").startswith(
                        "image/"
                    )
                    assert int(reply.getheader("Content-Length", "0")) > 0
                    continue
                if raw.query:
                    assert path == "/" and set(parse_qs(raw.query)) == {"s"} and not raw.fragment
                    html = fetch(client, path + "?" + quote(raw.query, safe="=+%"))
                    assert "noindex" in Head(html).tags["robots"]
                    continue
                section = history.get(path)
                if section:
                    client.request("GET", path)
                    res = client.getresponse()
                    res.read()
                    assert res.status == 301 and res.getheader("location") == section
                    path = section
                original, ident = table[unquote(path, errors="strict")]
                html = fetch(client, path)
                assert Head(html).tags["canonical"] == ORIGIN + original
                if raw.fragment:
                    assert raw.fragment in ("comments", "more-" + str(ident))
                    for doc in [html, fetch(client, path + "?amp=1")]:
                        assert doc.count(f'id="{raw.fragment}"') == 1
            except Exception as e:
                raise RuntimeError(f"Missing internal link at position {n}") from e
    return len(links)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int, choices=[4280, 4281])
    options(parser)
    args = parser.parse_args()
    port = args.port
    Target("vultr" if port == 4280 else "disposable")
    table = {}
    history = {r["path"]: r["canonical"] for r in aliases()}
    links = Counter()
    sensitive = []
    for p in posts():
        table[unquote(p["path"], errors="strict")] = (p["path"], p["id"])
        links.update(article_links(p))
        if any("/wp-admin/" in b.get("html", "") for b in p["doc"]["blocks"]):
            sensitive.append(p["id"])
    assert len(sensitive) == 2 and len(table) == 10389
    assert len(links) == 3403 and sum(links.values()) == 6435
    assert sum(n for url, n in links.items() if "#" in url) == 123
    if args.increment:
        for p in capture(args.increment)[1]:
            decoded = unquote(p["path"], errors="strict")
            assert decoded not in table
            assert not any("/wp-admin/" in b.get("html", "") for b in p["doc"]["blocks"])
            table[decoded] = (p["path"], p["id"])
            links.update(article_links(p))
    with closing(HTTPConnection("127.0.0.1", port, timeout=15)) as client:
        for ident in sensitive:
            for suffix in ("", "/versions/1"):
                client.request("GET", f"/api/articles/{ident}{suffix}")
                res = client.getresponse()
                body = res.read()
                assert res.status == 200 and not re.search(
                    rb"/wp-admin/|_wpnonce=|clear-breeze-cache", body, re.I
                )
    todo = list(enumerate(links, 1))
    with ThreadPoolExecutor(3) as pool:
        assert sum(
            pool.map(
                lambda batch: verify_links(port, table, history, batch), [todo[i::3] for i in range(3)]
            )
        ) == len(links)
    print(
        sum(links.values()),
        "links,",
        len(links),
        "unique targets,",
        sum(n for url, n in links.items() if "#" in url),
        "fragments, editor and prior copies OK",
    )


if __name__ == "__main__":
    main()
