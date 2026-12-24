"""Append a frozen public increment to the pinned private development database.

No origin connection. Only --commit persists rows. The restore/replay test, HTTP
checks and frozen cross-profile evidence must succeed before the private append.
"""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rehearse_increment as drill
import restore_check as db
from additions import feed_folder
from bundle import apply_bundle
from discussion_diff import audit
from increment import inspect, load
from increment_evidence import verify_discussions
from parity import compare
from press import history, protected
from publication import ARCHIVE, require
from snapshot_diff import STAMP, date, index, local, rows
from target import Target, TransferError
from verify_increment import check
from verify_media import revision


def metadata(stamp):
    return index(rows(ARCHIVE / "refreshed" / f"{stamp}.jsonl.gz"))


def source(capture, proof, meta, discussions, *, cumulative=False):
    for stamp in (capture, proof, meta, discussions):
        date(stamp, STAMP)
    require(
        capture <= proof <= min(meta, discussions)
        and max(meta, discussions) <= datetime.now(timezone.utc).strftime(STAMP),
        "Obtain both source checks after the public HTML and XML proof",
    )
    original = metadata(capture)
    require(original == metadata(meta), "Public articles changed after the increment was captured")
    folder = ARCHIVE / "increments" / capture
    if cumulative:
        verify_discussions(folder, original, discussions)
    else:
        additions = load(folder / "changes.json")
        result = audit(discussions, additions=additions)
        require(
            not result["differences"] and result["threads"] == len(original),
            "Discussion snapshot changed",
        )
    return len(original)


def unchanged(sql, tables, receipt, build):
    require(
        db.db_digest(sql, tables) == receipt, "Private database differs from verified recovery point"
    )
    require(revision() == build, "Private deployment changed")


def append(args):
    cutoff = source(args.capture, args.proof, args.meta, args.discussions)
    evidence = feed_folder((args.capture, args.proof), args.feeds)
    require(
        args.feeds <= min(args.meta, args.discussions), "Refresh source checks after recording the feeds"
    )
    for name in ("feed", "atom", "csfeed", "mdfeed", "car"):
        local(evidence / (name + ".xml"))
    posts, threads, images, links = inspect(args.capture, args.proof)
    n = len(posts)
    expected = set(compare(count=cutoff - n))
    require(expected.isdisjoint({p["id"] for p in posts}), "Increment would replace a previous article")
    dump, digest = db.verified_dump(args.dump)
    receipt, _ = db.offline_input(dump, digest)
    if args.commit:
        drill.run(args.dump, args.capture, args.proof, args.feeds)
    build = revision()
    check(links)
    target = Target("vultr")
    sql = target.sql
    tables = set(sql(db.INVENTORY_SQL).splitlines())
    unchanged(sql, tables, receipt, build)
    db.validate_exclusions(sql, tables)
    fences = db.boundaries(sql)
    require(
        fences["accounts"] == fences["scheduled"] == fences["pending"] == 0,
        "Expected an idle development snapshot",
    )
    ids = drill.initial(sql, posts)
    drill.verify_tags(sql, drill.tags(args.capture))
    require(
        set(map(int, sql("SELECT id FROM published").split())) == expected,
        "Public article inventory differs",
    )
    before, locked = drill.state(sql)
    previous = history(target)
    epoch = int(sql("SELECT epoch FROM reader_freshness"))
    predicted = apply_bundle(target, posts, threads, images)
    require(predicted[1:] == (n, 0), "Unexpected rollback trial counts")
    unchanged(sql, tables, receipt, build)
    print("Dry run rolled back. New attachments, posts, comments", *predicted, flush=True)
    if not args.commit:
        return
    actual = apply_bundle(target, posts, threads, images, commit=True, expect=(epoch, predicted[0]))
    require(actual == predicted, "Different insertion counts. Inspect committed state before continuing")
    growth = [n, n, actual[0], n, n, n, n]
    after = [a + b for a, b in zip(before, growth, strict=True)]
    require(
        drill.state(sql) == (after, locked) and after[0] == cutoff,
        "Unexpected database or dispatch change",
    )
    require(int(sql("SELECT epoch FROM reader_freshness")) > epoch, "Reader cache did not advance")
    drill.confirm_public(sql, ids, posts, threads)
    protected(target, previous)
    require(revision() == build, "Private deployment changed during readback")
    print("Verified private append", n, "public articles, total", cutoff, "with no dispatch")


def main():
    if not __debug__:
        sys.exit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--target", choices=["vultr"], required=True)
    for option in ("dump", "capture", "proof", "feeds", "meta", "discussions"):
        cli.add_argument("--" + option, required=True)
    cli.add_argument(
        "--commit",
        action="store_true",
        help="Rehearse in isolation and commit the verified private batch",
    )
    args = cli.parse_args()
    try:
        append(args)
    except TransferError as e:
        sys.exit(str(e))
    except Exception as e:
        sys.exit(f"Verification stopped ({type(e).__name__}). Inspect state before retrying.")


if __name__ == "__main__":
    main()
