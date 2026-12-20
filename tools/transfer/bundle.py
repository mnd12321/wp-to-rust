"""Combine the pinned COPY templates in one psql session. No destination or I/O by default."""

import re

from ingest import bind_rows, media_payload
from target import TransferError

# Expose only these templates. User data is hex encoded before composition.
DROP = {
    "assets.sql": ("matched", "incoming", "raw"),
    "articles.sql": ("notes", "blocks", "planned", "batch", "raw"),
    "comments.sql": ("incoming", "batch", "raw"),
}


def stage(name, rows):
    if name not in DROP:
        raise TransferError("Unknown transfer step")
    raw = bind_rows(name, rows).strip()
    if (
        raw.count("\nBEGIN;\n") != 1
        or not raw.endswith("\nCOMMIT;")
        or raw.count("COMMIT;") != 1
        or not re.match(r"^--[^\n]+\nBEGIN;\n", raw)
        or "\nSELECT pg_advisory_xact_lock(289222750);\n" not in raw
    ):
        raise TransferError("Unexpected transaction boundary")
    body = raw.split("\nBEGIN;\n", 1)[1].removesuffix("COMMIT;")
    temporary = re.findall(r"^CREATE TEMP TABLE ([a-z_]+)\b", body, re.M)
    if sorted(temporary) != sorted(DROP[name]) or re.search(
        r"^(?:BEGIN;|START TRANSACTION|ROLLBACK|END;|COMMIT)", body, re.M | re.I
    ):
        raise TransferError("Unexpected temporary scope")
    # Drop only our temporary relations. All templates also use ON COMMIT DROP.
    return body + "DROP TABLE " + ",".join("pg_temp." + t for t in DROP[name]) + ";\n"


def transaction(articles, threads, assets, *, commit=False):
    if type(commit) is not bool or not (0 < len(articles) <= 500) or len(articles) != len(threads):
        raise TransferError("Unexpected incremental batch size")
    if {p["id"] for p in articles} != {r["article"] for r in threads}:
        raise TransferError("Incomplete discussion list")
    text = (
        "\\set ON_ERROR_STOP on\nBEGIN;\nSET LOCAL statement_timeout='90s';\n"
        + stage("assets.sql", media_payload(assets))
        + stage("articles.sql", articles)
        + stage("comments.sql", threads)
    )
    if len(text) > 64 * 1024 * 1024:
        raise TransferError("Use a smaller increment")
    return text + ("COMMIT;\n" if commit else "ROLLBACK;\n")


def apply_bundle(target, articles, threads, assets, *, commit=False):
    result = target.sql(transaction(articles, threads, assets, commit=commit)).split()
    if len(result) != 3 or any(not v.isdecimal() for v in result):
        raise TransferError("Missing transfer counts. Check destination before any retry.")
    return tuple(map(int, result))
