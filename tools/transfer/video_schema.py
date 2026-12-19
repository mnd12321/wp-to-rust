"""Bind original article / video identifiers to verified imported films. Offline unless explicitly installed."""

import argparse
import json
import re
import sys
from hashlib import sha256

from ingest import apply
from search_reference import inventory
from target import Target, TransferError
from videos import ARCHIVE, ORIGIN, extract, require


def fingerprint(value):
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def number(text):
    require(isinstance(text, str) and re.fullmatch(r"#schema-[1-9][0-9]{0,9}", text))
    n = int(text.split("-")[1])
    require(n <= 2147483647)
    return n


def bind(video, head, proof, details):
    require(head["canonical"] == ORIGIN + video["path"])
    for field in ("canonical", "title"):
        require(proof[field] == details[field] == fingerprint(head[field]))
    refs = details["fields"]
    news = number(refs["identifier"])
    clip = number(refs["video"])
    require(news != clip and proof["facts"]["id"] == fingerprint(head["canonical"] + refs["identifier"]))
    require(
        type(refs["hasKeywords"]) is bool
        and refs["hasKeywords"] == (proof["facts"]["keywords"] != fingerprint([]))
    )
    return {k: video[k] for k in ("id", "path", "token", "source")} | {
        "article": news,
        "clip": clip,
        "hasKeywords": refs["hasKeywords"],
    }


def records():
    articles = inventory()

    def read(file):
        path = ARCHIVE / file
        require(path.is_file() and not path.is_symlink())
        seen = {}
        with path.open("rb") as evidence:
            for key, _, data in map(json.loads, evidence):
                require(type(key) is int and key not in seen and key in articles and data)
                seen[key] = data
        return seen

    proofs = read("facts-old.jsonl")
    details = read("facts-details.jsonl")
    require(proofs.keys() == articles.keys())
    data, _ = extract()
    results = [bind(v, articles[v["id"]], proofs[v["id"]], details[v["id"]]) for v in data["videos"]]
    require(len({v["id"] for v in results}) == len(results) > 0)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=["disposable", "vultr"])
    args = parser.parse_args()
    rows = records()
    print("Verified", len(rows), "video and article identifier pairs")
    if args.target:
        target = Target(args.target)
        print("Installed", apply(target, "video_schema.sql", rows), "pairs")


if __name__ == "__main__":
    try:
        main()
    except (TransferError, KeyError, ValueError, OSError):
        sys.exit("Cannot reconcile video identifiers with the saved public source")
