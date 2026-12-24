"""Join redacted WP, origin, XML and filesystem evidence. No writes to either site."""

from __future__ import annotations
from collections import defaultdict, Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import gzip, hashlib, json, os, re, sys, unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

class StoredImages(HTMLParser):
    """Require an explicit source in each archived image, independently of metadata."""

    def __init__(self):
        super().__init__()
        self.sources = []

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            sources = [v for k, v in attrs if k == "src"]
            if len(sources) != 1 or not sources[0]:
                raise ValueError("Unresolved image source in stored HTML")
            self.sources.append(sources[0])


ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".local"
DATA = CACHE / "dev/storage"
KST = timezone(timedelta(hours=9))
FULL = {"full"}
LARGE = {"1536x1536", "2048x2048"}
SIZES = LARGE | {"blog", "mini", "thumbnail", "medium", "medium_large", "large"}
RASTER = {"jpeg", "jpg", "png", "webp"}
PUBLIC = {
    "article",
    "page",
    "featured",
    "social",
    "setting",
    "layout",
    "sitemap",
    "html",
    "image_src",
    "term",
    "avatar",
    "comments",
}


def key(s):
    return hashlib.sha256(unicodedata.normalize("NFC", unquote(s)).encode()).digest()


def optional(x):
    return bytes.fromhex(x) if x != "-" else None


def parts(name):
    opener = gzip.open if name.suffix == ".gz" else open
    with opener(name, "rt", encoding="utf8") as f:
        for line in f:
            yield line.rstrip("\r\n").split("\t")


@dataclass(frozen=True, slots=True)
class Asset:
    size: int
    disk: int
    inode: int
    links: int
    modified: int
    ext: str
    side_of: bytes | None
    original: bytes | None
    digest: bytes | None


@dataclass(slots=True)
class Media:
    parent: int
    parent_type: str
    image: bool
    created: int
    full: bytes
    original: bytes | None
    optimized: str
    labels: set


def cost(members, skip, dedup):
    """Existing hard links already share bytes. Select one inode per exact content after exclusions."""
    chosen = {}
    for name, v in members.items():
        if name in skip:
            continue
        identity = v.digest if dedup and v.digest is not None else (0, v.inode)
        prev = chosen.get(identity)
        if prev is None or prev.disk < v.disk:
            chosen[identity] = v
    return len(chosen), sum(v.size for v in chosen.values()), sum(v.disk for v in chosen.values())


def stage(files, steps):
    total, baseline, before = cost(files, set(), False)
    prev = baseline
    skip = set()
    result = []
    for label, names in [("dedup", set()), *steps]:
        skip.update(names)
        n, active, blocks = cost(files, skip, True)
        result.append(
            dict(
                step=label,
                activeFiles=n,
                savedFiles=total - n,
                activeBytes=active,
                extraBytes=prev - active,
                savedBytes=baseline - active,
                allocatedSavings=before - blocks,
            )
        )
        assert prev >= active
        prev = active
    return result


def totals(files, keys):
    names = set(keys)
    return dict(
        files=len(names),
        bytes=sum(files[k].size for k in names),
        allocated=sum(files[k].disk for k in names),
    )


def public_links(paths):
    prefix = "https://econmingle.com/wp-content/uploads/"
    for xml in (CACHE / "http").glob("*-sitemap*.xml"):
        for loc in ElementTree.parse(xml).iterfind(".//{*}image/{*}loc"):
            if loc.text and loc.text.startswith(prefix):
                paths[key(loc.text[len(prefix) :])].add("sitemap")
    # Includes <source srcset>, images from OG and sampled feeds and templates.
    urls = re.compile(
        r'/wp-content/uploads/(20\d\d/[01]\d/[^"\'\s<>?#&\\]+?\.(?:png|jpe?g|avif|webp|gif|svg|mp4)(?:\.webp)?)(?=$|["\'\s<>&#?),;])',
        re.I,
    )
    for sample in (CACHE / "http").glob("*.body"):
        raw = sample.read_text(errors="ignore").replace(r"\/", "/")
        for name in urls.findall(raw):
            paths[key(name)].add("html")
    # Use the article parser independently from the metadata URL extractor.
    count = 0
    for _, body in parts(CACHE / "analysis/public-blocks.tsv.gz"):
        parser = StoredImages()
        parser.feed(bytes.fromhex(body).decode())
        parser.close()
        for src in parser.sources:
            p = urlsplit(src)
            if p.hostname not in ("econmingle.com", None) or not p.path.startswith(
                "/wp-content/uploads/"
            ):
                continue
            paths[key(p.path.removeprefix("/wp-content/uploads/"))].add("image_src")
            count += 1
    if count != 45065:
        raise ValueError("different public article snapshot")


def references():
    paths = defaultdict(set)
    media = {}
    notes = {}
    for t, raw, *x in parts(DATA / "references.tsv.gz"):
        if t == "A":
            parent, scope, img, stamp, full, old, opt, pre, post, labels = x
            media[int(raw)] = Media(
                int(parent),
                scope,
                img == "1",
                int(stamp),
                bytes.fromhex(full),
                optional(old),
                opt,
                set(labels.split(",")) if labels != "-" else set(),
            )
        elif t == "P":
            paths[bytes.fromhex(raw)].update(x[0].split(","))
        elif t == "N":
            notes[raw] = int(x[0])
        else:
            raise ValueError("bad export")
    public_links(paths)
    return media, paths, notes


def load_files():
    files = {}
    lengths = Counter()
    for k, n, allocated, ino, links, stamp, ext, role, base, original, checksum in parts(
        DATA / "files.tsv.gz"
    ):
        name = bytes.fromhex(k)
        if name in files or checksum in ("changed", "unreadable"):
            raise ValueError("incomplete data")
        asset = Asset(
            int(n),
            int(allocated),
            int(ino),
            int(links),
            int(stamp),
            sys.intern(ext),
            optional(base),
            optional(original),
            optional(checksum),
        )
        files[name] = asset
        if ext != "other" and asset.size:
            lengths[asset.size] += 1
    reference = {bytes.fromhex(k): int(n) for k, n, *_ in parts(CACHE / "analysis/files.tsv")}
    if not all(k in files and files[k].size == n for k, n in reference.items()):
        raise ValueError("file size changes require a refresh")
    for v in files.values():
        if v.size and v.ext != "other" and lengths[v.size] > 1 and not v.digest:
            raise ValueError("missing candidate byte comparison")
    if len(reference) != len(files):
        raise ValueError("unexpected additional files")
    return files


def exact(files, selection):
    grouped = defaultdict(list)
    for k in selection:
        d = files[k].digest
        if d:
            grouped[d].append(k)
    replicas = {k for g in grouped.values() if len(g) > 1 for k in g}
    sizes = Counter(len(g) for g in grouped.values() if len(g) > 1)
    before = cost({k: files[k] for k in replicas}, set(), False)
    after = cost({k: files[k] for k in replicas}, set(), True)
    return dict(
        groups=sum(sizes.values()),
        matchingPaths=len(replicas),
        maxCopies=max(sizes, default=0),
        extraPaths=before[0] - after[0],
        bytes=before[1] - after[1],
        allocated=before[2] - after[2],
    )


def origin():
    stats = {}
    seen = set()
    get = set()
    for k, *rest in parts(DATA / "logs.tsv.gz"):
        if k.startswith("@"):
            stats[k[1:]] = int(rest[0])
            continue
        name = bytes.fromhex(k)
        seen.add(name)
        if int(rest[0]) > 0:
            get.add(name)
    return stats, seen, get


def classify(files, media, paths, notes):
    now, seen, hits = origin()
    report = {"database": notes, "access": now}
    cutoff = now["max"] - 90 * 86400
    for when in ("min", "max"):
        now[when + "KST"] = datetime.fromtimestamp(now[when], KST).isoformat()
    images = {k: v for k, v in files.items() if v.ext != "other"}
    all_media = {k for k, m in media.items() if m.image}
    report["totals"] = totals(files, files)
    report["images"] = totals(images, images)
    report["inodeCount"] = len({v.inode for v in images.values()})
    report["hardlinks"] = sum(v.links > 1 for v in images.values())
    report["hashChecks"] = totals(images, (k for k, v in images.items() if v.digest))
    report["duplicates"] = exact(images, images)
    report["imageAttachments"] = len(all_media)
    report["unattachedInWP"] = sum(m.parent == 0 and m.image for m in media.values())
    report["requested"] = totals(images, hits & images.keys())
    report["publicURLCounts"] = {
        label: sum(label in x for x in paths.values())
        for label in ("image_src", "sitemap", "html", "article")
    }
    report["bodyMiss"] = sum("image_src" in sources and p not in images for p, sources in paths.items())
    report["zeroBytes"] = sum(v.size == 0 for v in images.values())
    kinds = defaultdict(set)
    owners = defaultdict(set)
    for ident, payload, kind, w, h in parts(CACHE / "analysis/refs.tsv"):
        k = bytes.fromhex(payload)
        i = int(ident)
        if i not in media or k not in files or files[k].size < 1:
            raise ValueError("broken metadata link")
        owners[k].add(i)
        if i in all_media:
            kinds[kind].add(k)
    for i, m in media.items():
        if m.full in images:
            owners[m.full].add(i)
    if {m.original for m in media.values() if m.original} != kinds["original"]:
        raise ValueError("backup manifest mismatch")
    metadata = set(owners) & images.keys()
    report["registered"] = totals(images, metadata)
    report["registeredFullDuplicates"] = exact(images, kinds["full"])
    report["registeredFull"] = totals(images, kinds["full"])
    alt = defaultdict(set)
    for k, v in images.items():
        if v.side_of is not None:
            alt[v.side_of].add(k)

    def pairs(keys):
        answer = set(keys)
        for k in keys:
            answer.update(alt.get(k, ()))
        return answer

    for base, sidecars in alt.items():
        if base in owners:
            for s in sidecars:
                owners[s].update(owners[base])
    all_sidecars = {s for group in alt.values() for s in group}
    report["sidecars"] = totals(images, all_sidecars)
    report["webp"] = totals(images, (k for k, v in images.items() if v.ext == "webp"))
    report["unregistered"] = totals(images, images.keys() - metadata)
    report["unregisteredSidecars"] = totals(images, all_sidecars - metadata)
    report["orphanSidecars"] = totals(
        images, (k for k in all_sidecars if images[k].side_of not in images)
    )
    report["unlinkedOther"] = totals(images, images.keys() - set(owners) - all_sidecars)
    report["notInFamily"] = totals(images, images.keys() - set(owners))
    report["webpSmaller"] = totals(
        images,
        (
            s
            for s in all_sidecars
            if images[s].side_of in images and images[images[s].side_of].size > images[s].size
        ),
    )
    report["positiveWebpDifference"] = sum(
        max(images[images[s].side_of].size - images[s].size, 0)
        for s in all_sidecars
        if images[s].side_of in images
    )
    families = defaultdict(set)
    for k, ids in owners.items():
        if k in images:
            for i in ids:
                families[i].add(k)
    inherited = defaultdict(set)
    for k, labels in paths.items():
        for ident in owners.get(k, ()):
            inherited[ident].update(labels)

    def support(ident):
        return inherited[ident] | media[ident].labels

    def related_members(ids):
        return {p for i in ids for p in families[i] if owners[p] <= ids}

    used = set(paths) | seen
    unused_public = {i for i in all_media if not support(i) & PUBLIC}
    no_refs = {i for i in unused_public if not support(i)}
    no_hits = {i for i in no_refs if not families[i] & seen and media[i].full in images}
    mature = {
        i
        for i in no_hits
        if 0 < media[i].created <= cutoff and all(images[k].modified <= cutoff for k in families[i])
    }
    unattached = {i for i in no_hits if media[i].parent == 0}
    raw = kinds["original"]
    scaled = {k for k in kinds["full"] if images[k].original}
    name_matches = {images[k].original for k in scaled if images[k].original in images}
    paired = {
        m.original
        for m in media.values()
        if m.original and m.full in scaled and images[m.full].original == m.original
    }
    smaller = {
        m.original
        for m in media.values()
        if m.original and m.full in images and images[m.full].size < images[m.original].size
    }

    def untouched(k):
        return k not in used and not alt.get(k, set()) & used

    no_direct = {k for k in raw if untouched(k)}
    old = {
        k for k in no_direct & paired & smaller if not (owners[k] - all_media) and k not in kinds["full"]
    }
    header_ok = set()
    primary_headers = 0
    for aid, main, stored, *raw_values in parts(DATA / "scaled.tsv.gz"):
        k, raw_path = bytes.fromhex(main), bytes.fromhex(stored)
        w, h, fmt, scale_bytes, ow, oh, orig_fmt, orig_bytes = map(int, raw_values)
        if (
            k not in scaled
            or media[int(aid)].full != k
            or images[k].size != scale_bytes
            or images[k].original != raw_path
        ):
            raise ValueError("inconsistent scaled name")
        primary_headers += 1
        if not orig_bytes:
            continue
        if (
            raw_path in raw
            and images[raw_path].size == orig_bytes
            and fmt == orig_fmt
            and min(w, h, ow, oh) > 0
            and w * h < ow * oh
            and scale_bytes < orig_bytes
        ):
            header_ok.add(raw_path)
    if primary_headers != len(scaled):
        raise ValueError("scaled files missing")
    # Animated originals, optimization failures and edited backup history are retained.
    eligible = {
        m.original
        for m in media.values()
        if m.original in header_ok
        and m.optimized in ("success", "already_optimized")
        and images[m.original].ext in ("jpg", "jpeg", "png")
        and "edit_backup" not in m.labels
    }
    # Keep observation (no request) separate from eligibility for a storage change.
    good = {
        i
        for i in all_media
        if media[i].optimized in ("success", "already_optimized")
        and media[i].full in images
        and images[media[i].full].ext in RASTER
        and (not media[i].original or media[i].original in eligible)
        and "edit_backup" not in media[i].labels
    }
    old = {k for k in old & eligible if owners[k] <= good}
    reviewable = {i for i in no_hits & good if not media[i].original or media[i].original in old}
    strict = unattached & mature & reviewable
    # Unused images still attached to live articles need explicit editorial review.
    report["missingPrimary"] = sum(media[i].full not in images for i in all_media)
    report["usage"] = {}
    report["existingSharedPaths"] = sum(len(v) > 1 for v in owners.values())
    report["alreadyUsedUnattached"] = sum(
        1 for i in all_media if media[i].parent == 0 and i not in no_hits
    )
    report["seoAndLogsUnattached"] = sum(
        1 for i in all_media if media[i].parent == 0 and (support(i) & PUBLIC or families[i] & hits)
    )
    for label, ids in [
        ("unusedPublic", unused_public),
        ("noRefs", no_refs),
        ("noRefsNoLogs", no_hits),
        ("older90", mature),
        ("unattached", unattached),
        ("strict", strict),
        ("reviewable", reviewable),
        ("hold", no_hits - reviewable),
        ("manual", reviewable - strict),
        ("stillParented", no_hits - unattached),
    ]:
        keys = related_members(ids)
        report["usage"][label] = {
            "attachments": len(ids),
            **totals(images, keys),
            "parentStates": dict(Counter(media[i].parent_type for i in ids)),
        }
    empty = related_members(reviewable)
    safest = related_members(strict)
    archived = pairs(old)
    report["original"] = {
        "scaledFiles": totals(images, scaled),
        "namedOriginalOnDisk": totals(images, name_matches),
        "untrackedNamedOriginalOnDisk": totals(images, name_matches - raw),
        "verifiedScaledDown": totals(images, header_ok),
        "verifiedStatic": totals(images, eligible),
        "registered": totals(images, raw),
        "paired": totals(images, paired),
        "smallerFull": totals(images, smaller),
        "requested": totals(images, raw & hits),
        "pageRefs": totals(images, raw & paths.keys()),
        "noDirect": totals(images, no_direct),
        "eligibleRaw": totals(images, old),
        "withSidecars": totals(images, archived),
        "perStatus": dict(Counter(m.optimized for m in media.values() if m.original)),
        "fullPairBytes": sum(
            images[m.full].size for m in media.values() if m.original and m.full in images
        ),
        "overlapUnusedBytes": totals(images, archived & empty)["bytes"],
    }

    def derived(keys):
        protected = kinds["full"] | raw
        return {
            k
            for k in keys - protected
            if untouched(k)
            and images[k].ext in RASTER
            and owners[k] <= good
            and all(owners[s] <= good for s in alt.get(k, ()))
        }

    report["sizes"] = {
        kind: {
            "total": totals(images, values),
            "requested": totals(images, values & hits),
            "noDirect": totals(images, derived(values)),
        }
        for kind, values in sorted(kinds.items())
        if kind in SIZES
    }
    large_set = set().union(*(kinds[s] for s in LARGE))
    all_sizes = set().union(*(kinds[s] for s in SIZES))
    no_large = derived(large_set)
    no_size = derived(all_sizes)
    report["large"] = {
        "total": totals(images, large_set),
        "noDirect": totals(images, no_large),
        "andSidecars": totals(images, pairs(no_large)),
    }
    report["derived"] = {
        "total": totals(images, all_sizes),
        "noDirect": totals(images, no_size),
        "andSidecars": totals(images, pairs(no_size)),
    }
    report["fullThenSizes"] = stage(
        images,
        [
            ("strict", safest),
            ("old", archived),
            ("reviewOther", empty),
            ("big", pairs(no_large)),
            ("allColdSizes", pairs(no_size)),
        ],
    )
    report["simple"] = stage(images, [("old", archived), ("strict", safest), ("reviewOther", empty)])
    report["limitedThenSizes"] = stage(
        images,
        [
            ("old", archived),
            ("strict", safest),
            ("big", pairs(no_large)),
            ("allColdSizes", pairs(no_size)),
        ],
    )
    report["nonDedup"] = {
        "strictOld": totals(images, archived | safest),
        "allOld": totals(images, archived | empty),
    }
    report["unassignedNoTraffic"] = totals(images, images.keys() - set(owners) - used)
    report["unassignedWActiveParent"] = sum(1 for i in no_hits if media[i].parent_type == "article")
    if (safest | empty | archived | pairs(no_size)) & used:
        raise ValueError("retirement overlaps named file evidence")
    # Keep the follow-up review list strictly outside the repository. No filenames or raw URLs.
    with (DATA / "review.tsv").open("w") as out:
        out.write("attachment_id\tclass\tmedia_files\tfamily_bytes\tparent_scope\toriginal_bytes\n")
        for i in sorted(no_hits | {i for i, m in media.items() if m.original}):
            m = media[i]
            tags = []
            if i in strict:
                tags.append("unattached_90d")
            elif i in reviewable:
                tags.append("manual_review")
            elif i in no_hits:
                tags.append("hold_family")
            if m.original:
                tags.append("eligible_original" if m.original in old else "keep_original")
            out.write(
                "\t".join(
                    map(
                        str,
                        [
                            i,
                            ",".join(tags),
                            len(families[i]),
                            sum(images[q].size for q in families[i]),
                            m.parent_type,
                            images[m.original].size if m.original else 0,
                        ],
                    )
                )
                + "\n"
            )
    return report


def main():
    os.umask(0o077)
    media, paths, notes = references()
    files = load_files()
    report = classify(files, media, paths, notes)
    temp = DATA / "report.tmp"
    temp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    temp.replace(DATA / "report.json")
    print("Summary contains aggregate counts only.")
    for k in ("images", "duplicates", "original", "usage", "fullThenSizes"):
        print(k, report[k])


if __name__ == "__main__":
    main()
