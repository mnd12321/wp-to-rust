"""GET-only rehearsal queue audit on the development server. Never submit a decision."""

import argparse
import json
import sys
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from time import monotonic

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from additions import capture, options
from compare_reference import expected_search, projected
from media_http import get
from publication import posts
from review import manifest


class Search(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.snippet = []
        self.feed(body.decode())

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") == "description" or a.get("property") == "og:description"):
            self.snippet.append(a["content"])


def main(port, pair=None):
    started = monotonic()
    issues = defaultdict(list)
    for item in manifest():
        issues[item["article"]].append({k: v for k, v in item.items() if k not in ("article", "token")})
    reference, _ = expected_search("vultr" if port == 4280 else "disposable", pair)
    from itertools import chain

    extra = capture(pair)[1] if pair else []
    effective = (projected(p, reference) for p in chain(posts(), extra))
    articles = {p["id"]: p for p in effective if p["hold"] or p["searchReview"]}
    print(sum(p["searchReview"] for p in articles.values()), "effective search reviews")
    found = set()
    recorded = recovered = external = 0
    for status in ["pending", "checked"]:
        page = 1
        n = 0
        while True:
            path = "/api/review?status=" + status + "&page=" + str(page)
            res = json.loads(get(path, port=port)[0])
            assert res["pending"] + res["checked"] == len(articles) and res["rehearsal"]
            assert res["total"] == res[status]
            for row in res["items"]:
                ident = row["id"]
                assert ident in articles and ident not in found
                found.add(ident)
                src = articles[ident]
                assert row["content"] == src["hold"] and row["search"] == src["searchReview"]
                assert (
                    row["live"] == 1
                    and row["path"] == src["path"]
                    and row["title"] == src["doc"]["title"]
                )
                assert (
                    row["ready"]
                    and len(row["evidence"]) == 64
                    and row["checked"] == (status == "checked")
                )
                assert row["issues"] == [
                    dict(d, retained=True) for d in sorted(issues[ident], key=lambda i: i["number"])
                ]
                for group in row["photos"].values():
                    for info in group:
                        assert info["width"] > 0 and info["height"] > 0
                        recorded += 1
                        recovered += int(info["recovered"])
                        external += int(bool(info["observed"]))
                if row["search"]:
                    for suffix in ["", "?amp=1"]:
                        fields = Search(get(row["path"] + suffix, port=port)[0]).snippet
                        assert fields == [row["description"]] * 2 and row["description"]
                n += 1
            if n == res["total"]:
                break
            assert n < res["total"] and len(res["items"]) == 24
            page += 1
        print(n, status, "read back in", round(monotonic() - started), "s")
    assert found == set(articles)
    assert (recorded, recovered, external) == (119, 2, 108)
    print(
        len(found),
        "published revisions, review causes, image addresses, search/OG pairs and block numbers match",
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("port", type=int, choices=[4280, 4281])
    options(cli)
    args = cli.parse_args()
    assert not args.increment or args.port == 4280
    main(args.port, args.increment)
