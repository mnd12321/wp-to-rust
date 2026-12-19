"""Verify storage scenarios by keeping bytes until their last local alias moves."""

from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path

CACHE = Path(__file__).resolve().parents[2] / ".local"
DATA = CACHE / "dev/storage"


def ledger():
    with (DATA / "review.tsv").open() as src:
        return {
            row["attachment_id"]: set(row["class"].split(","))
            for row in csv.DictReader(src, delimiter="\t")
        }


def rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as src:
        for line in src:
            yield line.rstrip("\r\n").split("\t")


def reconcile():
    report = json.loads((DATA / "report.json").read_text())
    if report["hardlinks"]:
        raise ValueError("This independent path check requires a snapshot without hard links.")
    labels = ledger()
    owners = defaultdict(set)
    types = {}
    possible_sizes = {}
    candidates = {
        "blog",
        "mini",
        "medium",
        "medium_large",
        "large",
        "thumbnail",
        "1536x1536",
        "2048x2048",
    }
    good = set()
    file_info = {}
    references = set()
    originals = set()
    protected = set()
    for ident, path, kind, *_ in rows(CACHE / "analysis/refs.tsv"):
        owners[path].add(ident)
        if kind in candidates:
            phase = 4 if kind in ("1536x1536", "2048x2048") else 5
            possible_sizes[path] = min(phase, possible_sizes.get(path, 6))
        if kind in ("full", "original"):
            types[path] = kind
    # Reuse the raw HTML/XML evidence extractor, not the eligibility or savings calculations.
    from analyze import public_links

    observed = defaultdict(set)
    public_links(observed)
    references.update(p.hex() for p in observed)
    links = {}
    for path, _, _, _, _, _, ext, role, base, *_ in rows(DATA / "files.tsv.gz"):
        file_info[path] = ext
        if role == "sidecar":
            links[base] = path
    for row in rows(DATA / "references.tsv.gz"):
        if row[0] == "P":
            references.add(row[1])
        if row[0] != "A" or row[4] != "1":
            continue
        _, ident, parent, _, _, created, main, old, state, _, _, sources = row
        owners[main].add(ident)
        if (
            state in ("success", "already_optimized")
            and file_info.get(main) in ("jpg", "jpeg", "png", "webp")
            and (old == "-" or file_info.get(old) in ("jpg", "jpeg", "png"))
            and "edit_backup" not in sources
        ):
            good.add(ident)
        tags = labels.get(ident, set())
        if "eligible_original" in tags:
            assert old != "-" and state in ("success", "already_optimized")
            originals.add(old)
        if "keep_original" in tags:
            protected.add(old)
        if "unattached_90d" in tags:
            assert parent == "0" and sources == "-"
            assert int(created) <= report["access"]["max"] - 90 * 86400

    in_log = {r[0] for r in rows(DATA / "logs.tsv.gz") if not r[0].startswith("@")}
    references.update(in_log)
    cold = {}
    for path, phase in possible_sizes.items():
        side = links.get(path)
        if path in types or path in references or side in references:
            continue
        if file_info.get(path) not in ("jpg", "jpeg", "png", "webp") or owners[path] - good:
            continue
        if side and owners.get(side, set()) - good:
            continue
        cold[path] = phase
        if side:
            cold[side] = phase
    # Stage 1 = pre-scaling original, 2 = old unattached, 3 = other quiet families,
    # 4 and 5 = responsive sizes, 6 = always kept.
    limited = {}
    # A byte can leave local storage only at the last stage of all its URL aliases.
    latest = {}
    tally = Counter()
    count = Counter()
    total = 0
    examples = set()
    raw_by_stage = Counter()
    moved_at = {}
    order = ("full", "original", "derived", "sidecar", "unmapped")
    classes = {}
    for path, n, _, _, _, stamp, ext, role, base, _, digest in rows(DATA / "files.tsv.gz"):
        if ext == "other":
            continue
        n = int(n)
        total += n
        oid = (n, digest if digest != "-" else "path-" + path)
        ids = owners.get(path, set()) | owners.get(base, set())
        phase = 6
        if path in originals or base in originals:
            phase = 1
        elif ids:
            if all("unattached_90d" in labels.get(i, ()) for i in ids):
                phase = 2
                assert int(stamp) <= report["access"]["max"] - 90 * 86400
            elif all(labels.get(i, set()) & {"manual_review", "unattached_90d"} for i in ids):
                phase = 3
        restricted_phase = phase if phase <= 2 else cold.get(path, 6)
        limited[oid] = max(limited.get(oid, 0), restricted_phase)
        phase = min(phase, cold.get(path, 6))
        if phase < 6:
            raw_by_stage[phase] += n
            moved_at[oid] = min(moved_at.get(oid, 6), phase)
            assert path not in references
            if path in protected or base in protected:
                examples.add(path)
        latest[oid] = max(latest.get(oid, 0), phase)
        category = types.get(path, "sidecar" if role == "sidecar" else "derived" if ids else "unmapped")
        rank = order.index(category)
        if oid in classes:
            bucket = order[max(rank, classes[oid])]
            tally[bucket] += n
            count[bucket] += 1
        classes[oid] = min(rank, classes.get(oid, rank))

    assert sum(tally.values()) == report["duplicates"]["bytes"]
    assert sum(count.values()) == report["duplicates"]["extraPaths"]
    assert total == report["images"]["bytes"]
    for step, expected in enumerate(report["simple"] + report["fullThenSizes"][4:]):
        kept = [key[0] for key, last in latest.items() if last > step]
        assert len(kept) == expected["activeFiles"]
        assert sum(kept) == expected["activeBytes"]
        assert total - sum(kept) == expected["savedBytes"]
    for step, expected in zip([0, 1, 2, 4, 5], report["limitedThenSizes"], strict=True):
        kept = [key[0] for key, last in limited.items() if last > step]
        assert len(kept) == expected["activeFiles"]
        assert sum(kept) == expected["activeBytes"]
    placement = []
    for i, proposal in enumerate(report["simple"] + report["fullThenSizes"][4:]):
        archived = sum(key[0] for key, earliest in moved_at.items() if earliest <= i)
        exclusive = sum(key[0] for key, last in latest.items() if last <= i)
        assert exclusive == proposal["savedBytes"] - report["duplicates"]["bytes"]
        placement.append(
            dict(
                step=proposal["step"],
                rawIncrement=raw_by_stage[i],
                removedFromServerBytes=exclusive,
                standaloneArchiveBytes=archived,
                sharedWithActiveBytes=archived - exclusive,
            )
        )
    assert sum(raw_by_stage[s] for s in (1, 2)) == report["nonDedup"]["strictOld"]["bytes"]
    assert sum(raw_by_stage[s] for s in (1, 2, 3)) == report["nonDedup"]["allOld"]["bytes"]
    print(
        json.dumps(
            {
                "placement": placement,
                "replicaBytes": dict(tally),
                "replicaFiles": dict(count),
                "protectedOriginalConflicts": len(examples),
            },
            indent=2,
        )
    )
    if examples:
        raise ValueError("A protected original appears in a broader review set.")


if __name__ == "__main__":
    reconcile()
