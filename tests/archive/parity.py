"""Match reader metadata across four views using only local anonymous digests.

The normal/AMP link, robots, layout fields and channel markup vary by profile.
verify_public and verify_release check those separately. Only sanitized hashes
are persisted, never tags, article text, external identifiers or profile keys.
"""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

from story_facts import fingerprint, stamp

digest = stamp
FACT_KEYS = frozenset("story." + k for k in fingerprint([{"@type": "NewsArticle"}]))

ROOT = Path(__file__).resolve().parents[2] / ".local/dev/archive"
KEYS = {"title", "description", "keywords", "canonical", "shortlink"}
PREFIXES = ("og:", "twitter:", "article:")


def semantic(key):
    return key in KEYS or key.startswith(PREFIXES)


def core(head):
    for key in head.repeated:
        if key != "article:tag" and (semantic(key) or key in {"robots", "amphtml"}):
            raise AssertionError("Duplicate search field in a reader document")
    fields = {k: v for k, v in head.tags.items() if semantic(k.lower())}
    fields["article:tag"] = head.article_tags
    return {
        "metadata": digest(fields),
        "schema": digest(head.values),
        **{"story." + k: v for k, v in fingerprint(head.values).items()},
        "description": digest(fields["description"]),
        "feeds": digest(sorted(head.subscriptions)),
    }


def valid(record):
    return (
        type(record) is dict
        and set(record) == ({"metadata", "schema", "description", "feeds"} | FACT_KEYS)
        and all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v) for v in record.values())
    )


def location(folder, mode):
    assert mode in {"http", "release"}
    return folder / f"seo-{mode}.json"


class Evidence:
    def __init__(self, mode, folder=ROOT):
        self.destination = location(folder, mode)
        self.rows = {}

    def add(self, ident, record):
        assert type(ident) is int and ident > 0 and ident not in self.rows and valid(record)
        self.rows[ident] = dict(record)

    def finish(self, count):
        assert len(self.rows) == count and count > 0
        assert self.destination.parent.is_dir() and not self.destination.is_symlink()
        fd, name = tempfile.mkstemp(dir=self.destination.parent)
        try:
            with os.fdopen(fd, "w") as writer:
                json.dump(sorted(self.rows.items()), writer, sort_keys=True, separators=(",", ":"))
            os.replace(name, self.destination)
        finally:
            Path(name).unlink(missing_ok=True)


def compare(folder=ROOT, count=10389):
    def load(mode):
        file = location(folder, mode)
        assert file.is_file() and not file.is_symlink()
        pairs = json.loads(file.read_bytes())
        assert type(pairs) is list and len(pairs) == count
        rows = {}
        for number, record in pairs:
            assert type(number) is int and number > 0 and number not in rows and valid(record)
            rows[number] = record
        return rows

    private, release = load("http"), load("release")
    assert private.keys() == release.keys(), "Different article inventory"
    for ident, row in private.items():
        diff = [k for k, v in row.items() if v != release[ident][k]]
        assert not diff, f"Mismatch for article {ident} ({', '.join(diff)})"
    return private


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 1:
        sys.exit("Run without flags")
    rows = compare()
    print(
        len(rows),
        "articles in four views. Metadata, descriptions, structured data and subscriptions agree.",
        digest(rows)[:16],
    )
