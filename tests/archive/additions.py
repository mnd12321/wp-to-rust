"""Add verified insert-only stories to a frozen comparison without replacing its evidence."""

import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from increment import inspect, load
from increment_evidence import additions
from parity import FACT_KEYS, Evidence, check_previous, compare
from publication import ARCHIVE, read_lines, require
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


def reader_packets(packets, snapshots):
    """DB import packets omit pixel measurements. Bind the offline evidence back by ID."""
    originals = {}
    for row in snapshots:
        require(row["id"] not in originals, "Repeated article in image evidence")
        originals[row["id"]] = row
    ids = {p["id"] for p in packets}
    require(len(packets) == len(ids) and ids == originals.keys(), "Mismatched image evidence")
    result = []
    for post in packets:
        source = originals[post["id"]]
        require(all(post[k] == source.get(k) for k in ("path", "hash", "doc")), "Image source changed")
        sizes = source.get("dimensions")
        paths = {b.get("variant") for b in post["doc"]["blocks"] if b["kind"] == "image"}
        require(
            isinstance(sizes, dict)
            and sizes.keys() == paths
            and all(
                isinstance(key, str)
                and key.startswith("/")
                and isinstance(pair, list)
                and len(pair) == 2
                and all(type(value) is int and value > 0 for value in pair)
                for key, pair in sizes.items()
            ),
            "Incomplete image dimensions",
        )
        result.append({**post, "dimensions": sizes})
    return result


def original_counts():
    return {p["article"]: p["total"] for p in read_lines(ARCHIVE / "confirmed-discussions.jsonl.gz")}


def count_updates(counts, approved):
    """Use only after capture() has reconciled the full approved thread ledger."""
    growth = Counter(row["article"] for row in approved)
    require(growth.keys() <= counts.keys(), "Unknown earlier discussion")
    return {i: (counts[i], counts[i] + n) for i, n in growth.items()}


def compare_increment(folder, earlier, added_ids):
    updates = count_updates(original_counts(), additions(folder.parent))
    combined = compare(folder, len(earlier) + len(added_ids), updates=updates)
    if added_ids & earlier.keys() or combined.keys() != (added_ids | earlier.keys()):
        raise ValueError("Unexpected incremental inventory")
    check_previous(earlier, combined, updates)
    return combined, len(updates)


def supplement(pair, truth, mode, save):
    if not pair:
        return [], Evidence(mode) if save else None
    folder, packets, media, heads, _ = capture(pair)
    packets = reader_packets(packets, read_lines(folder.parent / "posts.jsonl.gz"))
    updates = count_updates(truth["counts"], additions(folder.parent))
    truth["approvals"] = updates
    truth["counts"].update({i: after for i, (_, after) in updates.items()})
    extend(truth, packets, heads, media)
    return packets, Evidence(mode, folder, updates=updates) if save else None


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
