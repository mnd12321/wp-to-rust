"""Match archived JSON-LD field digests to four verified Rust profiles, without networking."""

import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from parity import FACT_KEYS, compare
from story_facts import address, stamp

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from search_reference import ARCHIVE, inventory, posts


def baseline(rows, heads):
    seen = set()
    snapshots = {}
    for i, _, record in rows:
        if type(i) is not int or i not in heads or i in seen:
            raise ValueError("Unexpected or duplicate article")
        seen.add(i)
        if record is None:
            raise ValueError(f"Missing graph evidence for article {i}")
        if set(record) != {"canonical", "title", "facts"} or any(
            record[k] != stamp(heads[i][k]) for k in ("canonical", "title")
        ):
            raise ValueError(f"Stale evidence for article {i}")
        parts = {"story." + k: v for k, v in record["facts"].items()}
        if set(parts) != FACT_KEYS or not all(
            isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in parts.values()
        ):
            raise ValueError(f"Malformed evidence for article {i}")
        # The prior publisher numbered the same three links with strings.
        # Only coerce after proving the complete ordered trail against the URL.
        url = heads[i]["canonical"]
        parsed = urlsplit(url)
        home = parsed._replace(path="/", query="", fragment="").geturl()
        section = parsed.path.strip("/").split("/")[0]
        steps = [home, home + "category/" + section + "/", address(url)]
        if parts["story.trail"] == stamp([[str(n), link] for n, link in enumerate(steps, 1)]):
            parts["story.trail"] = stamp([[n, link] for n, link in enumerate(steps, 1)])
        snapshots[i] = parts
    if seen != heads.keys():
        raise ValueError("Incomplete inventory")
    return snapshots


def differences(rows, previous):
    return {
        i: [k.removeprefix("story.") for k, val in evidence.items() if rows[i][k] != val]
        for i, evidence in previous.items()
    }


def verify_exceptions(discrepancy, reviews):
    if not discrepancy or reviews - {i for i in discrepancy}:
        raise ValueError("Missing archived stories")
    for number, fields in discrepancy.items():
        expected = ["description"] if number in reviews else []
        if fields != expected:
            raise ValueError(f"Review unanticipated graph details on article {number}")


def main():
    rows = compare()
    hosts = inventory()
    if rows.keys() != hosts.keys():
        raise ValueError("Mismatched inventories")
    file = ARCHIVE / "facts-old.jsonl"
    if not file.is_file() or file.is_symlink():
        raise ValueError("Missing baseline")
    with file.open("rb") as src:
        estimates = baseline(map(json.loads, src), hosts)
    discrepancy = differences(rows, estimates)
    print(
        "Stories",
        len(rows),
        "archived graphs",
        len(estimates),
        "unavailable",
        len(rows) - len(estimates),
    )
    print(
        "Changed field counts",
        dict(sorted(Counter(k for items in discrepancy.values() for k in items).items())),
    )
    print(
        "Identical fields",
        sorted(k[6:] for k in FACT_KEYS if all(k[6:] not in d for d in discrepancy.values())),
    )
    reference = ARCHIVE / "search-reference-vultr.jsonl"
    if not reference.is_file() or reference.is_symlink():
        raise ValueError("Missing projection record")
    reviews = {p["id"] for p in posts() if p["searchReview"]}
    with reference.open("rb") as data:
        for row in map(json.loads, data):
            if row["review"]:
                reviews.add(row["article"])
    verify_exceptions(discrepancy, reviews)
    print("Unclassified differences 0, editorial descriptions", len(reviews))


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 1:
        raise SystemExit("No arguments accepted")
    main()
