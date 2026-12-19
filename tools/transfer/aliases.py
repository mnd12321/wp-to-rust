"""Install only WordPress slug histories with captured 301 evidence for the same post."""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from urllib.parse import unquote

from ingest import apply
from publication import ARCHIVE, combined_maps, require
from target import Target, TransferError


def aliases():
    saved = json.loads((ARCHIVE / "confirmed-old-slugs.json").read_bytes())
    observed = json.loads((ARCHIVE / "confirmed-old-answers.json").read_bytes())
    current = {a["id"]: a["path"] for a in combined_maps()}
    existing = set(current.values())
    rows = []
    for source in saved:
        ident = source["id"]
        require(type(ident) is int and ident in current, "Unverified post ID")
        address = current[ident]
        base, slug, _ = address.rsplit("/", 2)
        old = source["old"]
        require(
            slug == source["current"]
            and re.fullmatch(r"(?:[A-Za-z0-9._-]|%[89a-f][a-f0-9]){1,640}", old)
            and old not in [".", ".."]
            and not any(c.isspace() or not c.isprintable() for c in unquote(old, errors="strict")),
            "Invalid slug history",
        )
        path = base + "/" + old + "/"
        require(
            path not in existing and observed.pop(path, None) == [301, True],
            "Missing prior redirect or conflicting path",
        )
        existing.add(path)
        rows.append(dict(id=ident, path=path, canonical=address))
    require(rows and not observed, "Redirect evidence does not match the snapshot")
    # One confirmed category change is identified by its exact (source, destination) pair.
    [move] = json.loads((ARCHIVE / "confirmed-section-change.json").read_bytes())
    old, new = move["path"], move["canonical"]
    require(
        move["first"] == 301
        and move["final"] == 200
        and datetime.fromisoformat(move["observed"]).tzinfo
        and old not in existing
        and current.get(move["id"]) == new
        and old.split("/")[2:] == new.split("/")[2:]
        and hashlib.sha256((old + "\n" + new).encode()).hexdigest()
        == "bf894e5e8f29c2ff977ffe27929f029beee45a59949f5c751ed6d1f6a88e5e1e",
        "Unexpected section change evidence",
    )
    rows.append(dict(id=move["id"], path=old, canonical=new))
    return rows


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--target", choices=["disposable", "vultr"])
    args = cli.parse_args()
    rows = aliases()
    print("Unambiguous old addresses", len(rows))
    if args.target:
        print("New aliases", apply(Target(args.target), "aliases.sql", rows))


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Unable to validate alias history")
