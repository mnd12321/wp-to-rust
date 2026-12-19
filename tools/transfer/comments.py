"""Offline validation and repeatable import of approved public comments only."""

import argparse
import json
import re
import sys
from datetime import datetime
from html import unescape

from ingest import apply
from publication import ARCHIVE, DELTA, read_lines, require
from target import Target, TransferError

# No visitor contact columns are exported. Also suppress likely contact details
# typed directly into public display names or text before transmission.
CONTACT = re.compile(
    r"[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|(?<!\d)01[016789][ .-]?\d{3,4}[ .-]?\d{4}(?!\d)|(?<!\d)(?:\d{1,3}[.]){3}\d{1,3}(?!\d)"
)


def display(text):
    return CONTACT.sub("[개인정보 비공개]", unescape(text))


def source():
    ids = {row["id"] for folder in (ARCHIVE, DELTA) for row in read_lines(folder / "posts.jsonl.gz")}
    threads = {}
    for meta in read_lines(ARCHIVE / "confirmed-discussions.jsonl.gz"):
        require(
            set(meta) == {"article", "total", "state"}
            and meta["article"] not in threads
            and meta["state"] in ("closed", "open")
            and type(meta["total"]) is int
            and meta["total"] >= 0,
            "Invalid discussion settings",
        )
        key = meta["article"]
        threads[key] = {
            "article": key,
            "open": meta["state"] == "open",
            "total": meta["total"],
            "items": [],
        }
    require(ids == threads.keys(), "Post set changed since the discussion snapshot")
    owners = {}
    items = list(read_lines(ARCHIVE / "confirmed-comments.jsonl.gz"))
    for row in items:
        require(
            set(row) == {"id", "article", "parent", "author", "content", "published"}
            and all(
                type(row[key]) is int and 0 <= row[key] < 200000000
                for key in ("id", "article", "parent")
            )
            and row["id"] > 0
            and row["id"] not in owners
            and row["article"] in threads,
            "Invalid public comment fields",
        )
        owners[row["id"]] = row["article"]
    depths = {}
    for row in sorted(items, key=lambda c: c["id"]):
        parent = row["sourceParent"] = row["parent"]
        if owners.get(parent) != row["article"]:
            row["parent"] = 0
        require(not row["parent"] or row["parent"] in depths, "Invalid comment order")
        depth = depths.get(row["parent"], 0) + 1
        require(depth <= 3, "Unexpected reply depth")
        depths[row["id"]] = depth
        for field, maximum in (("author", 1024), ("content", 4096)):
            text = display(row[field])
            require("\0" not in text and len(text.encode()) <= maximum, "Invalid display text")
            row[field] = text
        require(
            row["content"].strip() and datetime.fromisoformat(row["published"]).utcoffset() is not None,
            "Missing comment time or content",
        )
        threads[row["article"]]["items"].append(row)
    require(all(t["total"] == len(t["items"]) for t in threads.values()), "Public comment counts differ")
    return list(threads.values())


def batches(threads):
    group = []
    count = 0
    for row in threads:
        if group and (count + row["total"] > 4000 or len(group) >= 1600):
            yield group
            group = []
            count = 0
        group.append(row)
        count += row["total"]
    if group:
        yield group


def attachment():
    r = json.loads((ARCHIVE / "confirmed-photo-comment.json").read_bytes())
    prefix = "https://econmingle.com"
    require(
        r["response"] == 301
        and r["location"] == "article"
        and r["path"].count("/attachment/") == 1
        and re.fullmatch(r"/[a-z]+/[a-zA-Z0-9_.%-]+/attachment/[a-zA-Z0-9_.%-]+/", r["path"])
        and all(seg not in (".", "..") for seg in r["path"].split("/"))
        and r["guid"].startswith(prefix + "/wp-content/uploads/")
        and r["link"].startswith(prefix + r["path"] + "#")
        and r["link"].endswith("#comment-" + str(r["id"]))
        and all(ord(ch) >= 32 for ch in r["link"] + r["guid"])
        and not any(s in r["link"] for s in ["\\", "?"]),
        "Attachment redirect or feed evidence changed",
    )
    fields = {k: r[k] for k in ["id", "article", "asset", "published", "guid", "path", "link"]}
    return {**fields, **{k: display(r[k]).strip() for k in ["author", "content", "caption"]}}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--target", choices=["disposable", "vultr"])
    args = cli.parse_args()
    data = source()
    special = attachment()
    count = sum(t["total"] for t in data)
    n = sum(bool(i["sourceParent"] and not i["parent"]) for t in data for i in t["items"])
    print(
        len(data),
        "articles,",
        count,
        "approved comments,",
        n,
        "unavailable parents detached",
        flush=True,
    )
    if args.target:
        t = Target(args.target)
        added = sum(apply(t, "comments.sql", rows) for rows in batches(data))
        require(
            t.sql("SELECT count(*) FROM reader_comments WHERE id<200000000 AND attachment IS NULL")
            == str(count),
            "Unexpected historical count",
        )
        photo = apply(t, "attachment_comment.sql", [special])
        print(
            added,
            "article comments and",
            photo,
            "attachment comments added. Existing moderation retained",
        )


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Unable to reconcile public discussions")
