"""Prepare and check an insert-only continuation against its prior, fully verified release."""

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

import append_public as initial
import rehearse_increment as drill
import restore_check as db
from additions import feed_folder
from increment import inspect, load
from increment_evidence import uploads
from ingest import existing
from parity import compare
from press import history, protected
from publication import ARCHIVE, require
from snapshot_diff import local, valid_id
from storage_audit import verify_supplement
from supplement import PROTECTED, Increment, approvals, difference, new_labels, terms
from terms import inventory


def ids(records):
    values = [p["id"] for p in records]
    require(all(map(valid_id, values)) and len(values) == len(set(values)), "Invalid source identity")
    return ",".join(map(str, values)) or "NULL"


def added(current, prior, key):
    all_ = {key(r): r for r in current}
    require(
        len(all_) == len(current) and all(all_.get(key(r)) == r for r in prior),
        "Prior supplement changed or disappeared",
    )
    old = {key(r) for r in prior}
    return [r for r in current if key(r) not in old]


def load_ledger(folder):
    return terms(load(folder / "published-delta.json"))


def prepare(args):
    cutoff = initial.source(args.capture, args.proof, args.meta, args.discussions, cumulative=True)
    evidence = feed_folder((args.capture, args.proof), args.feeds)
    previous, proof = args.previous
    require(
        previous <= proof < args.capture and args.feeds <= min(args.meta, args.discussions),
        "Verify the prior proof, publication order and freshness of feeds",
    )
    for name in ("feed", "atom", "csfeed", "mdfeed", "car"):
        local(evidence / (name + ".xml"))
    current = inspect(args.capture, args.proof)
    previous_rows = inspect(previous, proof)
    packet = difference(current[:3], previous_rows[:3])
    before = ARCHIVE / "increments" / previous
    folder = ARCHIVE / "increments" / args.capture
    baseline = compare()
    prior = compare(before / proof, len(baseline) + len(previous_rows[0]))
    require(
        len(prior) + len(packet[0]) == cutoff
        and set(prior) == set(baseline) | {row["id"] for row in previous_rows[0]}
        and all(prior[k] == v for k, v in baseline.items())
        and prior.keys().isdisjoint(p["id"] for p in packet[0]),
        "Earlier comparison evidence changed",
    )
    labels = inventory()
    labels += new_labels(labels, load_ledger(before))
    fresh = new_labels(labels, load_ledger(folder))
    photos = uploads(folder)
    more = added(photos, uploads(before), lambda r: r.fingerprint)
    old_notes = approvals(before)
    comments = added(approvals(folder), old_notes, lambda r: r["id"])
    offsets = Counter(r["article"] for r in old_notes)
    for c in comments:
        c["expected"] += offsets[c["article"]]
    step = Increment(args.capture, more, fresh, comments)
    return Batch(step, packet, previous_rows, current, photos, set(prior), labels, cutoff)


@dataclass
class Batch:
    step: Increment
    packet: tuple
    previous: tuple
    cumulative: tuple
    photos: list
    earlier: set
    labels: list
    cutoff: int

    def status(self, sql):
        return self.step.status(sql, *self.packet)

    def apply(self, target, **kwargs):
        return self.step.transact(target, *self.packet, **kwargs)

    def resolve(self, target, *, installed=False):
        photos = self.step.photos
        if not photos:
            return
        by_sha = {r.digest: r for r in photos}
        match = existing(target, by_sha)
        if installed:
            require(match.keys() == by_sha.keys(), "Missing supplemental file")
        for r in photos:
            r.key, r.receipt = match.get(r.digest, (r.digest + "-wp", None))
            require(r.receipt is None, "Unexpected offloaded media")

    def stable(self, sql):
        # Compare the complete dispatch history and every comment except
        # the explicitly added IDs. They are checked separately, field by field.
        base = db.fingerprints((*PROTECTED, "comment_actions", "reader_comments"))
        guard = base.replace(
            "FROM reader_comments t)",
            f"FROM reader_comments t WHERE id NOT IN ({ids(self.step.comments)}))",
        )
        require(guard != base, "Missing comment protection")
        return sql(guard)

    def taxonomy(self, sql, done):
        expected = self.labels + (self.step.tags if done else [])
        present = sql("""SELECT json_build_object('id',id,'kind',kind,'name',name,'slug',slug)
            FROM automation_terms WHERE id<200000000 ORDER BY id""")
        require(
            list(map(json.loads, present.splitlines())) == sorted(expected, key=lambda t: t["id"]),
            "Term numbers or names changed",
        )
        drill.verify_tags(sql, {x["name"]: x["slug"] for x in expected if x["kind"] == "post_tag"})

    def before(self, target):
        sql = target.sql
        require(not self.status(sql), "Receipt exists. Use --status instead of applying the increment")
        require(
            set(map(int, sql("SELECT id FROM published").split())) == self.earlier,
            "Prior publication set differs",
        )
        self.taxonomy(sql, False)
        drill.confirm_public(sql, ids(self.previous[0]), *self.previous[:2])
        drill.initial(sql, self.packet[0])
        require(
            not sql(f"SELECT 1 FROM reader_comments WHERE id IN ({ids(self.step.comments)}) LIMIT 1"),
            "Approval already present",
        )
        if self.step.photos:
            hashes = ",".join("'" + r.fingerprint + "'" for r in self.step.photos)
            require(
                not sql(f"SELECT 1 FROM wp_image_routes WHERE path_hash IN ({hashes}) LIMIT 1"),
                "Earlier route found",
            )
        return (
            drill.state(sql)[0],
            self.stable(sql),
            history(target),
            int(sql("SELECT epoch FROM reader_freshness")),
        )

    def verify_approvals(self, sql):
        if not self.step.comments:
            return
        report = sql(f"""SELECT json_build_array(c.id,c.article_id,c.author,c.content,c.posted,c.status,
               c.parent,c.source_parent,d.original_count,d.accepting,c.attachment,c.version,
               (SELECT count(*) FROM reader_comments x WHERE x.article_id=c.article_id
                  AND x.attachment IS NULL AND x.id<200000000 AND x.status='approved'))
            FROM reader_comments c JOIN discussion_settings d USING(article_id)
            JOIN visible_comments v ON v.id=c.id AND v.article_id=c.article_id
            WHERE c.id IN ({ids(self.step.comments)})""")
        counts = Counter(r["article"] for r in self.step.comments)
        got = {r[0]: r for r in map(json.loads, report.splitlines())}
        require(len(got) == len(self.step.comments), "Missing approval")
        for row in self.step.comments:
            n = row["id"]
            t = got[n]
            a = row["article"]
            total = row["expected"] + counts[a]
            require(
                t[1:4] == [a, row["author"], row["content"]]
                and datetime.fromisoformat(row["published"]) == datetime.fromisoformat(t[4])
                and t[5:]
                == [
                    "approved",
                    row["parent"] or None,
                    row["parent"],
                    total,
                    row["accepting"],
                    None,
                    1,
                    total,
                ],
                "Added comment differs from the approval snapshot",
            )

    def after(self, target, previous=None, inserted=None):
        sql = target.sql
        require(self.status(sql), "Missing or conflicting import receipt")
        all_ids = self.earlier | {p["id"] for p in self.packet[0]}
        require(
            set(map(int, sql("SELECT id FROM published").split())) == all_ids
            and len(all_ids) == self.cutoff,
            "Changed inventory",
        )
        drill.confirm_public(sql, ids(self.cumulative[0]), *self.cumulative[:2])
        self.taxonomy(sql, True)
        self.verify_approvals(sql)
        objects = verify_supplement(sql, self.photos)
        if previous:
            before, locked, original, epoch = previous
            n = len(self.packet[0])
            growth = [n, n, inserted, n, n, n, n]
            require(
                drill.state(sql)[0] == [a + b for a, b in zip(before, growth, strict=True)]
                and self.stable(sql) == locked
                and int(sql("SELECT epoch FROM reader_freshness")) > epoch,
                "Changed dispatch, publication, discussion or freshness state",
            )
            protected(target, original)
        return objects
