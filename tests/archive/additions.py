"""Add verified insert-only stories to a frozen comparison without replacing its evidence."""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from increment import inspect, load
from parity import FACT_KEYS, Evidence
from publication import ARCHIVE, require
from snapshot_diff import STAMP, date
from story_facts import stamp


def extend(truth, packets, heads, media):
    ids = {p["id"] for p in packets}
    require(
        0 < len(packets) == len(ids)
        and ids == heads.keys()
        and not ids.intersection(truth["heads"])
        and not ids.intersection(truth["counts"]),
        "Repeated or incomplete incremental identity",
    )
    photos = {}
    for item in media:
        key = item["id"]
        record = (item["path"], item["width"], item["height"])
        require(
            key not in photos and truth["photos"].get(key, record) == record,
            "Changed or duplicate media reference",
        )
        photos[key] = record
    for p in packets:
        d = p["doc"]
        require(
            d["author"].strip() in truth["authors"]
            and (d["featured"] in photos or d["featured"] in truth["photos"]),
            "Unknown incremental byline or featured photo",
        )
    truth["heads"].update(heads)
    truth["counts"].update(dict.fromkeys(ids, 0))
    truth["photos"].update(photos)


def read_heads(folder, packets):
    heads = {}
    records = []
    for post in packets:
        i = post["id"]
        head, facts = load(folder / ("head.json" if len(packets) == 1 else f"head-{i}.json"))
        require(set("story." + k for k in facts) == FACT_KEYS, "Missing archived graph fields")
        heads[i] = head
        records.append(
            [
                i,
                "public",
                dict(canonical=stamp(head["canonical"]), title=stamp(head["title"]), facts=facts),
            ]
        )
    return heads, records


def capture(pair):
    name, proof = pair
    posts, _, media, _ = inspect(name, proof)
    folder = ARCHIVE / "increments" / name / proof
    heads, records = read_heads(folder, posts)
    return folder, posts, media, heads, records


def supplement(pair, truth, mode, save):
    if not pair:
        return [], Evidence(mode) if save else None
    folder, packets, media, heads, _ = capture(pair)
    extend(truth, packets, heads, media)
    return packets, Evidence(mode, folder) if save else None


def merge_maps(rows, packets):
    """Keep the evidence immutable. Rank Math orders this archive by source modification."""
    result = rows + packets
    require(
        len(result) == len({p["id"] for p in result}) == len({p["path"] for p in result}),
        "Duplicate article or path",
    )
    return sorted(result, key=lambda p: (datetime.fromisoformat(p["modified"]), p["id"]), reverse=True)


def feed_folder(pair, stamp):
    if pair is None and stamp is None:
        return None
    require(pair and stamp, "Supply both --increment CAPTURE PROOF and --feeds STAMP")
    name, proof = pair
    for value in (name, proof, stamp):
        date(value, STAMP)
    require(name <= stamp and name <= proof, "Stale XML capture")
    return ARCHIVE / "increments" / name / ("feeds-" + stamp)


def options(cli):
    cli.add_argument(
        "--increment",
        nargs=2,
        metavar=("CAPTURE", "PROOF"),
        help="Compare an additional verified capture and store its proof separately",
    )
