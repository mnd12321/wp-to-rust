"""Compare the offline release projection to saved publisher tags. Never log the identifiers."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from channels import SAVED, Page, extract, require
from channel_check import verify
from target import Target


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["disposable", "vultr"])
    args = parser.parse_args()
    target = Target(args.target)
    data = extract()
    require(json.loads(target.sql("SELECT profile FROM channel_config WHERE singleton")) == data)
    payload = verify(target, data, 4280 if args.target == "vultr" else 4281)
    for name, source in {
        "home": "home.html",
        "article": "article.body",
        "amp": "amp_query.body",
        "author": "author.body",
        "category": "category.body",
        "tag": "tag.body",
        "search": "search.body",
    }.items():
        captured = Page(SAVED / source)
        tags = captured.lookup("meta", "name", "robots")
        require(
            len(tags) == 1 and ('name="robots" content="' + tags[0]["content"] + '"') in payload[name]
        )
    for line in (SAVED / "robots.txt").read_text().splitlines():
        require(line.casefold().replace(" ", "") in payload["robots"].casefold().replace(" ", ""))
    print("Private profile matched. Search directives match seven saved document types.", flush=True)
    result = subprocess.run(
        ["node", "tests/browser/channels.mjs"],
        cwd=BASE,
        input=json.dumps(payload, ensure_ascii=False).encode(),
        timeout=75,
    )
    if result.returncode:
        raise SystemExit("Rendered tag check failed")


if __name__ == "__main__":
    main()
