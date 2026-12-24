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


def transition(old_schema, new_schema, before, after):
    if not (
        type(before) is int and type(after) is int and 0 <= before < after and old_schema != new_schema
    ):
        raise ValueError("Expected an approved increase in commentCount")
    return digest([old_schema, new_schema, before, after])


def core(head, *, approval=None):
    for key in head.repeated:
        if key != "article:tag" and (semantic(key) or key in {"robots", "amphtml"}):
            raise AssertionError("Duplicate search field in a reader document")
    fields = {k: v for k, v in head.tags.items() if semantic(k.lower())}
    fields["article:tag"] = head.article_tags
    result = {
        "metadata": digest(fields),
        "schema": digest(head.values),
        **{"story." + k: v for k, v in fingerprint(head.values).items()},
        "description": digest(fields["description"]),
        "feeds": digest(sorted(head.subscriptions)),
    }
    if approval is not None:
        before, after = approval
        story, *rest = head.values
        count = story.get("commentCount")
        if story.get("@type") != "NewsArticle" or type(count) is not int or count != after:
            raise ValueError("Comment count does not match the approved ledger")
        prior = digest([dict(story, commentCount=before), *rest])
        result["approval"] = transition(prior, result["schema"], before, after)
    return result


def check_previous(earlier, combined, changes):
    """The entire old graph must be reproducible by reverting only its approved count."""
    if not changes.keys() <= earlier.keys() <= combined.keys():
        raise ValueError("Unexpected discussion or missing older article")
    for ident, old in earlier.items():
        current = combined[ident]
        expected = old
        if ident in changes:
            schema = current["schema"]
            proof = transition(old["schema"], schema, *changes[ident])
            expected = dict(old, schema=schema, approval=proof)
        if current != expected:
            raise ValueError("Earlier metadata changed during insert")


def valid(record, *, changed=False):
    expected = {"metadata", "schema", "description", "feeds"} | FACT_KEYS
    if changed:
        expected.add("approval")
    return (
        type(record) is dict
        and set(record) == expected
        and all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v) for v in record.values())
    )


def location(folder, mode):
    assert mode in {"http", "release"}
    return folder / f"seo-{mode}.json"


class Evidence:
    def __init__(self, mode, folder=ROOT, *, updates=()):
        self.updates = frozenset(updates)
        self.destination = location(folder, mode)
        self.rows = {}

    def add(self, ident, record):
        assert type(ident) is int and ident > 0 and ident not in self.rows
        assert valid(record, changed=ident in self.updates)
        self.rows[ident] = dict(record)

    def finish(self, count):
        assert len(self.rows) == count and count > 0 and self.updates <= self.rows.keys()
        assert self.destination.parent.is_dir() and not self.destination.is_symlink()
        fd, name = tempfile.mkstemp(dir=self.destination.parent)
        try:
            with os.fdopen(fd, "w") as writer:
                json.dump(sorted(self.rows.items()), writer, sort_keys=True, separators=(",", ":"))
            os.replace(name, self.destination)
        finally:
            Path(name).unlink(missing_ok=True)


def compare(folder=ROOT, count=10389, *, updates=()):
    expected = frozenset(updates)

    def load(mode):
        file = location(folder, mode)
        assert file.is_file() and not file.is_symlink()
        pairs = json.loads(file.read_bytes())
        assert type(pairs) is list and len(pairs) == count
        rows = {}
        for number, record in pairs:
            assert type(number) is int and number > 0 and number not in rows
            assert valid(record, changed=number in expected)
            rows[number] = record
        assert expected <= rows.keys()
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
