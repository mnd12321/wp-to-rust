"""Transactional guard for cumulative, insert-only WordPress evidence on a private destination."""

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from hashlib import sha256
from html import unescape
from urllib.parse import unquote

from bundle import append_guard, stage, transaction
from comments import display, source
from increment_evidence import additions
from ingest import Record
from publication import ARCHIVE, require
from snapshot_diff import STAMP, date, rows, valid_id
from target import TransferError


class ReceiptMismatch(TransferError):
    """The stored receipt is valid, but identifies a different set of source records."""


def difference(current, prior):
    """Keep shared photos in the verification set. Do not import a previous article again."""
    result = []
    for n, (new, old) in enumerate(zip(current, prior, strict=True)):
        key = "article" if n == 1 else "id"
        lookup = {p[key]: p for p in new}
        previous = {p[key]: p for p in old}
        require(
            len(new) == len(lookup)
            and len(old) == len(previous)
            and all(lookup.get(i) == value for i, value in previous.items()),
            "New capture changes or omits previous evidence",
        )
        result.append([p for p in new if n == 2 or p[key] not in previous])
    require(len(result) == 3 and result[0] and result[1] and result[2], "No new articles")
    return tuple(result)


def normalized(value):
    return unicodedata.normalize("NFC", value).casefold()


def new_labels(known, incoming):
    used = {row["id"]: row for row in known}
    require(len(used) == len(known), "Duplicate term ID")
    names = {(r["kind"], normalized(r["name"])) for r in known}
    slugs = {(r["kind"], normalized(unquote(r["slug"], errors="strict"))) for r in known}
    new = []
    for row in incoming:
        i, kind, name, slug = (row[k] for k in ("id", "kind", "name", "slug"))
        if i in used:
            require(used[i] == row, "Changed public term")
            continue
        decoded = unquote(slug, errors="strict")
        n = (kind, normalized(name))
        s = (kind, normalized(decoded))
        require(
            valid_id(i)
            and kind == "post_tag"
            and n not in names
            and s not in slugs
            and 0 < len(name) <= 150
            and name == name.strip()
            and 0 < len(slug) <= 640
            and re.fullmatch(r"(?:[a-z0-9._-]|%[0-9a-f]{2})+", slug)
            and decoded not in (".", "..")
            and not re.search(r"[\\/?#\x00-\x1f]", decoded),
            "New term is ambiguous or not a tag",
        )
        used[i] = row
        names.add(n)
        slugs.add(s)
        new.append(row)
    return sorted(new, key=lambda t: t["id"])


def terms(posts):
    return [dict(t, name=unescape(t["name"])) for p in posts for t in p["terms"]]


def check_reply_paths(threads, notes):
    """Check the same three visible levels as the published comment renderer."""
    by_id = {
        item["id"]: (thread["article"], item["parent"]) for thread in threads for item in thread["items"]
    }
    for item in notes:
        ident = item["id"]
        require(
            valid_id(ident)
            and ident not in by_id
            and type(item["parent"]) is int
            and 0 <= item["parent"] < ident,
            "Approval identifier or reply order differs",
        )
        by_id[ident] = (item["article"], item["parent"])

    # Resolve all records first since the evidence may be newest-first.
    for item in notes:
        ancestor = item["parent"]
        for _ in range(2):
            if not ancestor:
                break
            require(
                ancestor in by_id and by_id[ancestor][0] == item["article"],
                "Reply requires a verified parent on the same article",
            )
            ancestor = by_id[ancestor][1]
        require(not ancestor, "Reply exceeds the three visible levels")


def approvals(folder):
    comments = additions(folder)
    threads = {t["article"]: t for t in rows(ARCHIVE / "confirmed-discussions.jsonl.gz")}
    result = []
    for row in comments:
        thread = threads[row["article"]]
        safe = dict(row, expected=thread["total"], accepting=thread["state"] == "open")
        for name, limit in (("author", 1024), ("content", 4096)):
            safe[name] = display(row[name])
            require(
                "\0" not in safe[name] and len(safe[name].encode()) <= limit,
                "Approved comment cannot round-trip",
            )
        require(
            safe["content"].strip()
            and valid_id(row["id"])
            and type(row["parent"]) is int
            and 0 <= row["parent"] < row["id"],
            "Invalid approval",
        )
        result.append(safe)
    if any(item["parent"] for item in result):
        check_reply_paths(source(), result)
    return result


# Counts are checked inside the transaction, full table digests again in the rehearsal.
PROTECTED = (
    "events",
    "requests",
    "delivery_changes",
    "delivery_jobs",
    "delivery_intents",
    "delivery_attempts",
    "delivery_retries",
    "distribution_changes",
    "staff_accounts",
    "inquiry_mailbox",
)
COUNTS = "ARRAY[" + ",".join("(SELECT count(*) FROM " + t + ")" for t in PROTECTED) + "]"


APPEND_LOCKS = f"""LOCK TABLE wp_append_receipts,reader_tags,automation_terms,reader_comments,discussion_settings,
 wp_image_routes,wp_image_owners,media_objects,{",".join(PROTECTED)} IN SHARE ROW EXCLUSIVE MODE NOWAIT;"""


def first_stage(name, rows):
    # psql consumes COPY data only in an active SQL branch. Always load
    # hex evidence into the temporary table before deciding to skip writes.
    template = stage(name, rows)
    marker = "\n\\.\n"
    require(template.count(marker) == 1, "Missing temporary COPY boundary")
    prefix, tail = template.split(marker, 1)
    replay = "DROP TABLE pg_temp.raw;\n"
    if name == "routes.sql":
        replay += "SELECT 0;\n"
    return prefix + marker + "\\if :first_append\n" + tail + "\\else\n" + replay + "\\endif\n"


@dataclass
class Increment:
    capture: str
    photos: list[Record]
    tags: list[dict]
    comments: list[dict]

    def digest(self, articles, threads, assets):
        date(self.capture, STAMP)
        files = [
            {k: v for k, v in asdict(r).items() if k not in ("key", "receipt")} for r in self.photos
        ]
        parts = [self.capture, articles, threads, assets, files, self.tags, self.comments]
        return sha256(
            json.dumps(parts, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()

    def status(self, sql, articles, threads, assets):
        code = self.digest(articles, threads, assets)
        # Synchronize with an in-flight connection before interpreting absence.
        result = sql(f"""BEGIN;
SET LOCAL lock_timeout='8s';
SELECT pg_advisory_xact_lock(289222750);
SELECT fingerprint FROM wp_append_receipts WHERE capture='{self.capture}';
COMMIT;""")
        if result == "":
            return False
        require(isinstance(result, str) and re.fullmatch("[0-9a-f]{64}", result), "Invalid receipt")
        if result != code:
            raise ReceiptMismatch("Different evidence already recorded under this capture")
        return True

    def script(self, articles, threads, assets, *, commit=False, expect=None):
        code = self.digest(articles, threads, assets)
        require(
            all(r.key and not r.receipt for r in self.photos), "Verify immutable photo objects first"
        )
        body = transaction(articles, threads, assets, commit=commit, expect=expect)
        # Wrap the unmodified article stages. Pinned templates still control all COPY boundaries.
        anchor = "SET LOCAL statement_timeout='90s';\n" + append_guard(articles, assets, expect)
        prefix, sep, tail = body.partition(anchor)
        require(sep and tail, "Unexpected batch boundary")
        start = f"""SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(289222750);
{APPEND_LOCKS}
DO $$BEGIN
 IF EXISTS(SELECT FROM wp_append_receipts WHERE capture='{self.capture}' AND fingerprint<>'{code}')
    OR (SELECT last_value FROM content_id)<200000000 OR (SELECT last_value FROM comment_id)<200000000
 THEN RAISE EXCEPTION 'Stale or conflicting public append'; END IF;
END$$;
SELECT NOT EXISTS(SELECT FROM wp_append_receipts WHERE capture='{self.capture}') AS first_append \\gset
CREATE TEMP TABLE protected_counts ON COMMIT DROP AS SELECT {COUNTS} AS values_before;
"""
        extras = first_stage("supplement.sql", [{"tags": self.tags, "approved": self.comments}])
        if self.photos:
            extras += first_stage("routes.sql", [asdict(r) for r in self.photos])
        finish = f"""DO $$BEGIN
 IF (SELECT values_before FROM protected_counts) IS DISTINCT FROM {COUNTS}
 THEN RAISE EXCEPTION 'Unexpected side effects during public append'; END IF;
END$$;
\\if :first_append
INSERT INTO wp_append_receipts(capture,fingerprint) VALUES ('{self.capture}','{code}');
\\endif
"""
        last = "COMMIT;\n" if commit else "ROLLBACK;\n"
        require(tail.endswith(last), "Unexpected transaction ending")
        sql = prefix + sep + start + extras + tail.removesuffix(last) + finish + last
        require(len(sql) <= 64 * 1024 * 1024, "Use a smaller supplemental batch")
        return sql

    def transact(self, target, articles, threads, assets, *, commit=False, expect=None):
        query = self.script(articles, threads, assets, commit=commit, expect=expect)
        result = target.sql(query).split()
        require(
            len(result) == 3 + bool(self.photos) and all(k.isdecimal() for k in result),
            "Unknown operation counts. Check the receipt before any retry",
        )
        if self.photos:
            require(
                int(result[0]) == (len(self.photos) if int(result[-2]) else 0), "Unexpected route growth"
            )
        return tuple(map(int, result[-3:]))
