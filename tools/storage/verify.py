"""Independent arithmetic checks over the redacted read-only scan, without importing the classifier."""

from collections import Counter
from pathlib import Path
import gzip, json

DATA = Path(__file__).resolve().parents[2] / ".local/dev/storage"


def check():
    r = json.loads((DATA / "report.json").read_text())
    counts = Counter()
    hashes = Counter()
    inodes = set()
    bytes_total = file_count = duplicate_hits = duplicate_bytes = 0
    sizes_direct = {}
    with gzip.open(DATA / "files.tsv.gz", "rt") as handle:
        for row in handle:
            path, size, blocks, inode, nlinks, stamp, ext, role, base, orig, digest = row.strip().split(
                "\t"
            )
            if ext == "other":
                continue
            count = int(size)
            counts[(count, digest != "-")] += 1
            if inode in inodes:
                continue
            inodes.add(inode)
            file_count += 1
            bytes_total += count
            if digest != "-":
                assert len(digest) == 64
                ref = (count, digest)
                if hashes[ref]:
                    duplicate_hits += 1
                    duplicate_bytes += count
                hashes[ref] += 1
            if orig != "-":
                sizes_direct[path] = count
    assert all(n < 2 or checked or length == 0 for (length, checked), n in counts.items())
    assert file_count == r["inodeCount"]
    assert duplicate_hits == r["duplicates"]["extraPaths"]
    assert duplicate_bytes == r["duplicates"]["bytes"]
    assert sum(n > 1 for n in hashes.values()) == r["duplicates"]["groups"]
    assert sum(n for n in hashes.values() if n > 1) == r["duplicates"]["matchingPaths"]
    assert (
        sum(r["usage"][key]["attachments"] for key in ["unattached", "stillParented"])
        == r["usage"]["noRefsNoLogs"]["attachments"]
    )
    with gzip.open(DATA / "scaled.tsv.gz", "rt") as handle:
        originals = raw_n = scaled_n = scaled_total = 0
        for row in handle:
            i, f, h, *digits = row.strip().split("\t")
            width, height, typ, n, ow, oh, otype, raw = map(int, digits)
            assert sizes_direct[f] == n
            scaled_n += 1
            if raw:
                assert ow * oh > width * height and raw > n and typ == otype
                originals += 1
                scaled_total += n
                raw_n += raw
    assert scaled_n == r["original"]["scaledFiles"]["files"]
    assert originals == r["original"]["verifiedScaledDown"]["files"]
    assert raw_n == r["original"]["registered"]["bytes"]
    assert scaled_total == r["original"]["fullPairBytes"]
    assert r["simple"][-1]["savedBytes"] == r["fullThenSizes"][3]["savedBytes"]
    assert (
        r["usage"]["hold"]["attachments"] + r["usage"]["reviewable"]["attachments"]
        == r["usage"]["noRefsNoLogs"]["attachments"]
    )
    assert r["limitedThenSizes"][:3] == r["simple"][:3]
    for route in ["simple", "fullThenSizes", "limitedThenSizes"]:
        total = 0
        for result in r[route]:
            total += result["extraBytes"]
            assert result["savedBytes"] == total and result["activeBytes"] == bytes_total - total
    assert r["fullThenSizes"][2]["savedBytes"] <= duplicate_bytes + r["nonDedup"]["strictOld"]["bytes"]
    print(
        "Independent checks OK: duplicate bytes, scaled pairs, candidate partitions, overlap and remaining size"
    )


if __name__ == "__main__":
    check()
