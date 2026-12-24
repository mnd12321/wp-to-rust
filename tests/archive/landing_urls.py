"""Validate stored first-party landing addresses before mapping to private paths."""

import re
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

LOCAL = Path(__file__).resolve().parents[2] / ".local"
ORIGIN = "https://econmingle.com"


def as_path(value):
    if not value.startswith(ORIGIN + "/") or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Unexpected inbound origin")
    parsed = urlsplit(value)
    if (
        parsed.query not in ("", "amp=1")
        or "#" in value
        or "//" in parsed.path
        or re.search("%(?![0-9a-fA-F]{2})", parsed.path)
    ):
        raise ValueError("Unexpected inbound URL form")
    for segment in parsed.path.split("/"):
        raw = unquote(segment, errors="strict")
        if raw in (".", "..") or any(c in "/\\?#" or ord(c) < 32 or ord(c) == 127 for c in raw):
            raise ValueError("Invalid landing segment")
    return quote(parsed.path, safe="/%"), parsed.query
