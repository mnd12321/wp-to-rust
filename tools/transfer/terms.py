"""Reuse WordPress IDs from public post metadata, without accessing any accounts."""

import argparse
import json
from html import unescape
from itertools import chain

from ingest import apply
from publication import ARCHIVE, combined_directory, delta_input, read_lines, require
from target import Target, TransferError


def inventory():
    terms = {}
    slugs = set()
    names = set()
    for post in chain(read_lines(ARCHIVE / "metadata.jsonl.gz"), delta_input()):
        for r in post["terms"]:
            ident = r["id"]
            kind = r["kind"]
            require(
                type(ident) is int and 0 < ident < 200000000 and kind in ("post_tag", "category"),
                "Invalid term",
            )
            name = unescape(r["name"])
            slug = r["slug"]
            require(
                0 < len(name) <= 150 and 0 < len(slug) <= 640 and slug == slug.lower(),
                "Invalid term text",
            )
            item = dict(id=ident, kind=kind, name=name, slug=slug)
            if ident in terms:
                require(terms[ident] == item, "One ID maps to distinct terms")
                continue
            require((kind, name.lower()) not in names and (kind, slug) not in slugs, "Term collision")
            terms[ident] = item
            names.add((kind, name.lower()))
            slugs.add((kind, slug))
    directory = {(x["name"], x["slug"]) for x in combined_directory() if x["kind"] == "tag"}
    require(
        {(n["name"], n["slug"]) for n in terms.values() if n["kind"] == "post_tag"} == directory,
        "Public tags differ",
    )
    return [terms[i] for i in sorted(terms)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("disposable", "vultr"))
    args = parser.parse_args()
    items = inventory()
    count = sum(row["kind"] == "post_tag" for row in items)
    print(count, "tag IDs and", len(items) - count, "section IDs consistent with public posts.")
    if args.target:
        t = Target(args.target)
        inserted = apply(t, "terms.sql", items)
        returned = t.sql(
            "SELECT row_to_json(x) FROM (SELECT id,kind,name,slug FROM automation_terms WHERE id<200000000 ORDER BY id) x;"
        )
        require([json.loads(s) for s in returned.splitlines()] == items, "Term readback mismatch")
        print(inserted, "inserted. All term IDs verified.")


if __name__ == "__main__":
    try:
        main()
    except TransferError as e:
        raise SystemExit(str(e))
