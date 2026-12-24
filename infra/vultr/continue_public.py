"""Compare a cumulative public increment and replay only the new subset.

Defaults to a disposable, network-free restore. Destination dry run, commit and
receipt lookup require --target vultr. Never touches the source or changes DNS.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import append_public as initial
import rehearse_increment as drill
import restore_check as db
from append_set import prepare
from increment_evidence import data
from ingest import stage
from press import verify_objects
from publication import ARCHIVE, require
from target import Target, TransferError
from verify_increment import check
from verify_media import revision


class Rejected(TransferError):
    """Only the specific, expected guard can satisfy a negative drill."""


def diagnose(stderr):
    # Never echo COPY rows, SQL parameters, relation names or driver diagnostics.
    state = re.search(rb"(?m)^ERROR:\s+([0-9A-Z]{5}):\s+([^\r\n]*)", stderr)
    if state:
        code, reason = state.groups()
        if code == b"55P03" and reason.startswith(b"could not obtain lock on relation "):
            return "busy"
        if code == b"P0001":
            if reason == b"Missing imported article or invalid thread":
                return "thread"
            if reason == b"Append checkpoint changed":
                return "checkpoint"
    return "unrecognized"


class Scratch(drill.Replica):
    def sql(self, statement):
        if "NOWAIT;" not in statement:
            return super().sql(statement)
        require(
            self.env.get("ECON_INTEGRATION_TEST") == "disposable"
            and re.fullmatch("[0-9]{11}", self.env.get("ECON_TEST_RUN", ""))
            and statement.startswith("\\set ON_ERROR_STOP on\nBEGIN;\n"),
            "Exclusive validation belongs to the disposable restore only",
        )
        locks = re.findall(
            r"(?m)^LOCK TABLE ([a-z_,\n ]+) IN SHARE ROW EXCLUSIVE MODE NOWAIT;", statement
        )
        require(
            locks
            and all(re.fullmatch("[a-z_]+", t.strip()) for group in locks for t in group.split(",")),
            "Unknown lock inventory",
        )
        for attempt in range(3):
            proc = subprocess.run(
                ["site/ops/psql.sh", "-qAt", "-v", "VERBOSITY=verbose"],
                cwd=db.BASE,
                env=self.env,
                input=statement.encode(),
                capture_output=True,
                timeout=500,
            )
            if not proc.returncode:
                return proc.stdout.decode().strip()
            kind = diagnose(proc.stderr)
            if kind in ("thread", "checkpoint"):
                raise Rejected(kind)
            require(
                kind == "busy" and attempt < 2,
                "Restored transaction rejected without a recognized test result",
            )
            # All statements ran inside a transaction that failed to take a
            # NOWAIT lock. Let automatic maintenance on restored tables finish.
            # Never retry a network error, ambiguous commit, or the live target.
            super().sql(
                "BEGIN;SET LOCAL lock_timeout='90s';LOCK TABLE "
                + ",".join(locks)
                + " IN SHARE ROW EXCLUSIVE MODE;ROLLBACK;"
            )
        raise TransferError("Restore is busy")


def counts(plan, result):
    require(result[1:] == (len(plan.packet[0]), 0), "Unexpected publication or discussion growth")


def drill_copy(args, plan):
    dump, digest = db.verified_dump(args.dump)
    summary, _ = db.offline_input(dump, digest)
    with db.empty_database() as env:
        target = Scratch(env)
        sql = target.sql
        db.restore_database(env, dump, sql)
        tables = set(sql(db.INVENTORY_SQL).splitlines())
        require(db.db_digest(sql, tables) == summary, "Unexpected recovery point")
        db.validate_exclusions(sql, tables)
        print("Database restored and verified", flush=True)
        if "wp_append_receipts" not in tables:
            sql((db.BASE / "site/migrations/038_append_receipts.sql").read_text())
            tables = set(sql(db.INVENTORY_SQL).splitlines())
            summary = db.db_digest(sql, tables)
        before = plan.before(target)
        plan.resolve(target)
        trial = plan.apply(target)
        counts(plan, trial)
        require(
            not plan.status(sql) and db.db_digest(sql, tables) == summary, "Dry run changed database"
        )
        posts, threads, assets = plan.packet
        damaged = [dict(threads[0], total=1), *threads[1:]]
        for altered, epoch, reason in [
            (damaged, before[3], "thread"),
            (threads, before[3] + 1, "checkpoint"),
        ]:
            try:
                plan.step.transact(target, posts, altered, assets, commit=True, expect=(epoch, trial[0]))
            except Rejected as exc:
                require(str(exc) == reason, "Failure in an earlier stage does not prove final rollback")
                continue
            raise TransferError("Unexpected success with a damaged thread or stale checkpoint")
        require(
            not plan.status(sql) and db.db_digest(sql, tables) == summary, "Late rejection leaked state"
        )
        print("Rollback, invalid final stage and stale epoch verified", flush=True)
        result = plan.apply(target, commit=True, expect=(before[3], trial[0]))
        require(result == trial, "Rollback and commit counts differ")
        plan.after(target, before, trial[0])
        db.require_isolation(sql)
        print("First append receipt and preserved history verified", flush=True)
        committed = db.db_digest(sql, tables)
        # Simulate lost commit response, including a conflicting manifest under the same ID.
        require(plan.status(sql), "Missing committed receipt")
        try:
            plan.step.status(sql, [dict(posts[0], hash="f" * 64), *posts[1:]], threads, assets)
        except TransferError:
            pass
        else:
            raise TransferError("Mismatched lookup accepted")
        require(
            plan.apply(target, commit=True) == (0, 0, 0) and db.db_digest(sql, tables) == committed,
            "Replay changed a table, sequence or reader epoch",
        )
        print("Lost response, mismatched receipt and zero-write replay verified", flush=True)
        drill.reader(target, plan.cumulative[0], assets, args.capture, args.proof, args.feeds)
        db.require_isolation(sql)
        return result


def report(target, plan, build, *, previous=None, inserted=None):
    objects = plan.after(target, previous, inserted)
    if objects:
        verify_objects(target, objects)
    check(plan.cumulative[3], extras=plan.photos)
    require(build == revision(), "Changed deployment during readback")
    print("Verified private receipt and files. Published", plan.cutoff, flush=True)


def private(args, plan):
    build = revision()
    target = Target("vultr")
    sql = target.sql
    if plan.status(sql):
        report(target, plan, build)
        return
    if args.status:
        print("No committed receipt. Inspect the recovery point before a new attempt.")
        return
    dump, digest = db.verified_dump(args.dump)
    summary, _ = db.offline_input(dump, digest)
    tables = set(sql(db.INVENTORY_SQL).splitlines())

    def unchanged():
        initial.unchanged(sql, tables, summary, build)
        db.validate_exclusions(sql, tables)
        fences = db.boundaries(sql)
        require(
            fences["accounts"] == fences["scheduled"] == fences["pending"] == 0,
            "Private database is not idle",
        )

    unchanged()
    before = plan.before(target)
    # Do not publish a URL until immutable file writes and every old link pass.
    skip = {r.fingerprint for r in plan.step.photos}
    prior = [r for r in plan.photos if r.fingerprint not in skip]
    check({k: v for k, v in plan.cumulative[3].items() if k not in skip}, extras=prior)
    if args.commit:
        tested = drill_copy(args, plan)
        unchanged()
        if plan.step.photos:
            root = ARCHIVE / "increments" / args.capture
            n = stage(target, plan.step.photos, lambda r: data(root, r))
            verify_objects(target, {r.key: (r.digest, r.size) for r in plan.step.photos})
            print("Verified staged files", len(plan.step.photos), "new objects", n, flush=True)
    else:
        plan.resolve(target)
    trial = plan.apply(target)
    counts(plan, trial)
    unchanged()
    require(not plan.status(sql), "Unexpected receipt during dry run")
    print("Private rollback passed. Extra attachments and stories", *trial[:2], flush=True)
    if not args.commit:
        return
    require(tested == trial, "Restore and destination differ")
    try:
        result = plan.apply(target, commit=True, expect=(before[3], trial[0]))
        require(result == trial, "Different private commit counts")
    except Exception as exc:
        raise TransferError(
            "Commit response uncertain. Inspect --status before any other action."
        ) from exc
    report(target, plan, build, previous=before, inserted=trial[0])


def main():
    if not __debug__:
        sys.exit("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("dump", "capture", "proof", "feeds", "meta", "discussions"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--previous", nargs=2, metavar=("CAPTURE", "PROOF"), required=True)
    p.add_argument("--target", choices=["vultr"])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--commit", action="store_true")
    args = p.parse_args()
    if not args.target and (args.status or args.commit):
        p.error("--status or --commit requires --target vultr")
    plan = prepare(args)
    print(
        "Verified cumulative evidence. Additional articles, tags, paths, approvals",
        len(plan.packet[0]),
        len(plan.step.tags),
        len(plan.step.photos),
        len(plan.step.comments),
        flush=True,
    )
    if args.target:
        private(args, plan)
    else:
        drill_copy(args, plan)


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        import traceback

        frame = traceback.extract_tb(exc.__traceback__)[-1]
        sys.exit(f"Stopped on {type(exc).__name__} at {Path(frame.filename).name}:{frame.lineno}")
