"""Exercise the actual published block projections in a sealed, offline PostgreSQL restore."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from itertools import chain
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "infra/vultr"), str(BASE / "tools/transfer")]
import restore_check as recovery
from increment import inspect
from publication import SAMPLE, check_post, posts, require
from target import TransferError

FIELDS = {"kind", "sourceKey", "asset", "level", "html", "variant", "alt", "caption", "credit"}
KINDS = {"heading", "image", "paragraph", "legacy"}
HEX = re.compile("[a-f0-9]{64}")
ROW = """
SELECT json_build_array(a.id,i.source_digest,v.doc->'blocks')
FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live)
JOIN wp_imports i ON i.article_id=a.id
WHERE a.id>%s AND NOT a.in_trash AND a.published_at<=statement_timestamp()
ORDER BY a.id LIMIT 400;
"""


def fingerprint(blocks):
    require(type(blocks) is list and blocks, "Empty editor projection")
    compact = []
    for b in blocks:
        require(
            type(b) is dict
            and b.keys() <= FIELDS
            and b.get("kind") in KINDS
            and isinstance(b.get("sourceKey"), str)
            and HEX.fullmatch(b["sourceKey"]),
            "Unrecognized source block",
        )
        for k, v in b.items():
            if k in ("level", "asset"):
                ok = (v is None and k == "asset") or (type(v) is int and 0 <= v < 2**53)
            else:
                ok = type(v) is str or (k == "variant" and v is None)
            require(ok, "Block field type mismatch")
        compact.append({k: v for k, v in b.items() if v not in (0, None, "")})
    return hashlib.sha256(json.dumps(compact, ensure_ascii=False, sort_keys=True).encode()).digest()


class Ledger:
    def __init__(self, items):
        self.expected = {}
        self.counts = Counter()
        for p in items:
            ident, blocks = p["id"], p["doc"]["blocks"]
            require(
                type(ident) is int and 0 < ident < 200000000 and ident not in self.expected,
                "Unexpected or duplicate source ID",
            )
            self.expected[ident] = (p["hash"], fingerprint(blocks))
            self.counts.update(b["kind"] for b in blocks)
        require(self.expected, "No source material")
        self.remaining = iter(sorted(self.expected))
        self.last = 0

    def header(self):
        order = "".join(f"{n}\n" for n in sorted(self.expected))
        return {
            "stories": len(self.expected),
            "blocks": dict(self.counts),
            "order": hashlib.sha256(order.encode("ascii")).hexdigest(),
        }

    def take(self, ident, digest, blocks):
        require(
            type(ident) is int and ident == next(self.remaining, None),
            "Out-of-order, unexpected or missing article",
        )
        require(
            self.expected[ident] == (digest, fingerprint(blocks)),
            "Restored editor content differs from the verified projection",
        )
        self.last = ident

    def finish(self):
        require(self.last == max(self.expected), "Incomplete editor replay")


def prove_initial(p, first, media):
    """Prove the two original pilot encodings without accepting changed content."""
    require(
        all(first[k] == p[k] for k in ("id", "path", "guid", "source", "hash")), "Pilot identity changed"
    )
    before = first["doc"]["blocks"]
    after = p["doc"]["blocks"]
    fingerprint(before)
    require(len(before) == len(after), "Pilot length changed")
    links = images = 0
    for a, b in zip(before, after, strict=True):
        if fingerprint([a]) == fingerprint([b]):
            continue
        original = dict(a)
        if a["kind"] == "image" and not a.get("variant"):
            path = b.get("variant")
            require(
                path
                and path in p["dimensions"]
                and media.get(a.get("asset")) == (path, *p["dimensions"][path]),
                "Pilot photo does not resolve to the same URL and dimensions",
            )
            original["variant"] = path
            images += 1
        elif a["kind"] == "paragraph":
            # The first converter already inserted the exact attributes used by Rust.
            original["html"], n = re.subn(
                r'(<a href="[^"<>]+") rel="noopener noreferrer">', r"\1>", a.get("html", "")
            )
            require(n == 1, "Unexpected pilot link convention")
            links += 1
        require(fingerprint([original]) == fingerprint([b]), "Pilot block changed")
    return links, images


def compare_pilots(pairs, sql):
    ids = sorted({b["asset"] for p, _ in pairs for b in p["doc"]["blocks"] if b["kind"] == "image"})
    require(ids and all(type(n) is int and n > 0 for n in ids), "Missing pilot media")
    photos = sql(
        "SELECT json_build_array(id,path,width,height) FROM media WHERE id IN ("
        + ",".join(map(str, ids))
        + ")"
    )
    media = {n: (path, w, h) for n, path, w, h in map(json.loads, photos.split("\n"))}
    require(set(ids) == media.keys(), "Lost pilot attachment")
    links = images = 0
    for post, first in pairs:
        a, b = prove_initial(post, first, media)
        links += a
        images += b
    print(
        "Matched pilot terms, link attributes and attachment URLs with dimensions",
        len(pairs),
        links,
        images,
        flush=True,
    )


def original(capture, proof):
    additions = inspect(capture, proof)[0]
    for p in additions:
        check_post(p)
    originals = json.loads(SAMPLE.read_bytes())["articles"]
    samples = {s["id"]: s for s in originals}
    require(len(originals) == len(samples) == 10, "Unexpected pilot sample")
    pairs = []

    def entries():
        for p in chain(posts(), additions):
            first = samples.pop(p["id"], None)
            if first is not None:
                pairs.append((p, first))
            yield p

    ledger = Ledger(entries())
    require(
        len(ledger.expected) == 10389 + len(additions) and additions and not samples,
        "Unverified combined set",
    )
    return ledger, pairs


def replay(ledger, sql):
    header = ledger.header()
    n = header["stories"]
    require(
        sql("SELECT count(*) FROM wp_imports") == str(n)
        and sql("SELECT count(*) FROM published") == str(n),
        "Dump is not the expected publication set",
    )
    require(
        sql("SELECT count(*) FROM wp_blocks") == str(sum(ledger.counts.values())), "Block count differs"
    )
    print(n, "verified articles and", dict(ledger.counts), "from immutable evidence", flush=True)
    # The program has no network or URL input. Untrusted post strings never appear in commands,
    # diagnostics, profiles, environment variables or temporary files.
    with subprocess.Popen(
        ["node", "tests/browser/archive-blocks.mjs", "--restored"],
        cwd=BASE,
        stdin=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as browser:
        try:
            browser.stdin.write((json.dumps(header) + "\n").encode())
            while rows := sql(ROW % ledger.last):
                for line in rows.split("\n"):
                    ident, digest, blocks = json.loads(line)
                    ledger.take(ident, digest, blocks)
                    packet = json.dumps({"id": ident, "blocks": blocks}, ensure_ascii=False)
                    browser.stdin.write(packet.encode() + b"\n")
            ledger.finish()
            browser.stdin.close()
            require(browser.wait(timeout=120) == 0, "Browser rejected the editor replay")
        finally:
            if browser.poll() is None:
                browser.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", required=True, metavar="DUMP")
    parser.add_argument("--increment", nargs=2, required=True, metavar=("CAPTURE", "PROOF"))
    args = parser.parse_args()
    dump, digest = recovery.verified_dump(args.offline)
    summary, _ = recovery.offline_input(dump, digest)
    ledger, pairs = original(*args.increment)
    with recovery.empty_database() as env:

        def sql(stmt):
            return recovery.run(["site/ops/psql.sh", "-qAt"], env, stmt.encode()).decode().strip()

        recovery.restore_database(env, dump, sql)
        tables = set(sql(recovery.INVENTORY_SQL).splitlines())
        recovery.validate_exclusions(sql, tables)
        require(recovery.db_digest(sql, tables) == summary, "Wrong recovery snapshot")
        recovery.require_isolation(sql)
        print("Verified isolated database", len(recovery.scope(tables)), "content tables", flush=True)
        compare_pilots(pairs, sql)
        # A pre-existing immutable revision can have the exact earlier encoding.
        # Resolve only revision 1 of a known pilot. Other records remain byte-checked.
        initial = {p["id"]: fingerprint(old["doc"]["blocks"]) for p, old in pairs}
        for line in sql(
            "SELECT json_build_array(a.id,a.live,v.doc->'blocks') FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,1) WHERE a.id IN ("
            + ",".join(str(i) for i in initial)
            + ")"
        ).splitlines():
            ident, live, blocks = json.loads(line)
            digest, canonical = ledger.expected[ident]
            defined = fingerprint(blocks)
            require(defined in (initial[ident], canonical), "Unknown pilot version")
            if live == 1 and defined == initial[ident]:
                ledger.expected[ident] = digest, initial[ident]
        replay(ledger, sql)
        recovery.require_isolation(sql)
        require(recovery.db_digest(sql, tables) == summary, "Editor exercise changed backup contents")
        print("All table digests unchanged after the offline exercise", flush=True)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required")
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, TransferError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, TransferError) else "Offline editor test interrupted")
