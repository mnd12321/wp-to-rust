"""Map read-only request counts to a fixed public inventory. Never retain raw requests."""

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from urllib.parse import unquote

REQUEST = re.compile(
    rb'^[^"\n]{1,384}\[[0-9A-Za-z:/+ -]{26}\] "(?:GET|HEAD) (/[^ ]{0,2047}) HTTP/[\d.]+" (\d{3}) '
)
INVALID = re.compile(r"%(?:2f|5c|3f|23)|%(?![\da-f]{2})", re.I)


def token(path):
    if not path.startswith("/") or "//" in path or INVALID.search(path):
        return None
    try:
        path = unicodedata.normalize("NFC", unquote(path, errors="strict"))
    except UnicodeError:
        return None
    if {"..", "."} & set(path.split("/")) or re.search(r"[\x00-\x1f\x7f?#\\]", path):
        return None
    return hashlib.sha256(path.encode()).hexdigest()


class Summary:
    def __init__(self, known):
        self.known = known
        self.counts = defaultdict(Counter)
        self.seen = set()
        self.unavailable = defaultdict(lambda: [0, 0])

    def add(self, line):
        match = REQUEST.match(line)
        if not match:
            return
        raw, status = match.groups()
        if raw.startswith((b"/wp-", b"/?s=", b"/cdn-cgi/")):
            return
        path, sep, query = raw.partition(b"?")
        if sep and query != b"amp=1":
            return
        try:
            key = token(path.decode())
        except UnicodeError:
            return
        if key not in self.known:
            return
        counts = self.counts[self.known[key]]
        if key not in self.seen:
            counts["unique"] += 1
            self.seen.add(key)
        if sep:
            counts["amp"] += 1
        group = {
            b"200": "ok",
            b"304": "ok",
            b"301": "redirect",
            b"302": "redirect",
            b"404": "missing",
            b"410": "gone",
        }.get(status)
        counts[group or ("server" if status.startswith(b"5") else "other")] += 1
        if status == b"404" or status.startswith(b"5"):
            self.unavailable[key, bool(sep)][int(status != b"404")] += 1

    def failures(self):
        """Index only the supplied, pre-validated public list, never a path from a request."""
        index = {key: i for i, key in enumerate(sorted(self.known))}
        return sorted([index[k], amp, *totals] for (k, amp), totals in self.unavailable.items())

    def result(self):
        return {group: dict(counters) for group, counters in self.counts.items()}
