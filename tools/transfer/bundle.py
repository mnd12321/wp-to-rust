"""Combine the pinned COPY templates in one psql session. No destination or I/O by default."""

import re

from ingest import bind_rows, media_payload
from target import TransferError

# Expose only these templates. User data is hex encoded before composition.
DROP = {
    "supplement.sql": ("labels", "approved", "raw"),
    "routes.sql": ("owners", "proposed", "raw"),
    "assets.sql": ("matched", "incoming", "raw"),
    "search_reference.sql": ("additions", "incoming", "evidence", "raw"),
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


def append_guard(articles, assets, expect):
    if expect is None:
        return ""
    epoch, new_media = expect
    if (
        type(epoch) is not int
        or not 0 < epoch < 2**63
        or type(new_media) is not int
        or not 0 <= new_media <= len(assets)
    ):
        raise TransferError("Invalid append checkpoint")

    def ids(records):
        keys = [x["id"] for x in records]
        if (
            not keys
            or not all(type(k) is int and 0 < k < 200000000 for k in keys)
            or len(set(keys)) != len(keys)
        ):
            raise TransferError("Invalid or repeated public ID")
        return ",".join(map(str, keys))

    # Hold the same advisory lock as the COPY stages. Fail immediately on a
    # concurrent writer, without blocking ordinary reads during the import.
    return f"""SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(289222750);
LOCK TABLE articles,media,reader_freshness IN SHARE ROW EXCLUSIVE MODE NOWAIT;
DO $$BEGIN
 IF (SELECT epoch FROM reader_freshness) IS DISTINCT FROM {epoch}
   OR EXISTS(SELECT FROM articles WHERE id IN ({ids(articles)}))
   OR (SELECT count(*) FROM media WHERE id IN ({ids(assets)}))<>{len(assets) - new_media}
 THEN RAISE EXCEPTION 'Append checkpoint changed'; END IF;
END$$;
"""


def search_stage(articles):
    rows = []
    for p in articles:
        if "reference" not in p:
            continue
        ref = p["reference"]
        if (
            not isinstance(ref, dict)
            or ref.get("article") != p["id"]
            or ref.get("path") != p["path"]
            or ref.get("source") != p["hash"]
            or ref.get("review") is not False
            or not isinstance(ref.get("defaults"), dict)
            or not set(ref["defaults"]) <= {"seoDescription"}
        ):
            raise TransferError("Incompatible supplemental metadata")
        rows.append(ref)
    if not rows:
        return ""
    body = stage("search_reference.sql", rows)
    marker = "SELECT count(*) FROM additions;"
    if body.count(marker) != 1:
        raise TransferError("Unexpected reference stage")
    return body.replace(marker, r"SELECT count(*) AS appended_search_count FROM additions \gset")


def transaction(articles, threads, assets, *, commit=False, expect=None):
    if type(commit) is not bool or not (0 < len(articles) <= 500) or len(articles) != len(threads):
        raise TransferError("Unexpected incremental batch size")
    if {p["id"] for p in articles} != {r["article"] for r in threads}:
        raise TransferError("Incomplete discussion list")
    text = (
        "\\set ON_ERROR_STOP on\nBEGIN;\nSET LOCAL statement_timeout='90s';\n"
        + append_guard(articles, assets, expect)
        + stage("assets.sql", media_payload(assets))
        + stage("articles.sql", articles)
        + search_stage(articles)
        + stage("comments.sql", threads)
    )
    if len(text) > 64 * 1024 * 1024:
        raise TransferError("Use a smaller increment")
    return text + ("COMMIT;\n" if commit else "ROLLBACK;\n")


def apply_bundle(target, articles, threads, assets, *, commit=False, expect=None):
    result = target.sql(transaction(articles, threads, assets, commit=commit, expect=expect)).split()
    if len(result) != 3 or any(not v.isdecimal() for v in result):
        raise TransferError("Missing transfer counts. Check destination before any retry.")
    return tuple(map(int, result))
