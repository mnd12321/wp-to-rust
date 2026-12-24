"""Replay sanitized Search Console coverage examples on the private loopback only.

Use only redacted paths. Never read a raw export, follow a remote Location,
replay a token, or print a URL, query string or page body.
"""

import argparse
import json
import re
import sys
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from verify_media import revision

ROOT = Path(__file__).resolve().parents[2] / ".local/gsc"


def safe(path):
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.startswith("//")
        or len(path) > 1500
    ):
        return False
    if not re.fullmatch(r"[/0-9a-zA-Z._%~*:-]+(?:\?amp=1)?", path):
        return False
    decoded = unquote(urlsplit(path).path, errors="strict")
    return not (
        decoded.startswith("//")
        or re.search(r"[\x00-\x1f\\@?#]|\.\.", decoded)
        or ".env" in decoded.casefold()
    )


def request(path):
    if not safe(path):
        raise ValueError("Unredacted or unsupported URL")
    with closing(HTTPConnection("127.0.0.1", 4280, timeout=20)) as c:
        c.request("GET", path, headers={"Accept-Encoding": "identity"})
        r = c.getresponse()
        body = r.read(16 * 1024**2)
        if (
            len(body) >= 16 * 1024**2
            or "no-store" not in r.getheader("cache-control", "")
            or "noindex" not in r.getheader("x-robots-tag", "")
        ):
            raise ValueError("Private response required")
        return r.status, r.getheader("location", ""), body


def verify(cases, moves, get=request):
    redirects = {row["source"]: row["target"] for row in moves}
    assert len(redirects) == len(moves) and all(item["status"] == 301 for item in moves)
    assert {r["path"] for r in cases if r["kind"] == "redirect"} == redirects.keys()
    seen = Counter()
    for row in cases:
        path = row["path"]
        kind = row["kind"]
        status, dest, body = get(path)
        if kind == "redirect":
            assert status == 301 and dest == redirects[path] and safe(dest) and "?" not in dest
            code, loop, article = get(dest)
            assert code == 200 and not loop
            assert ('rel="canonical" href="https://econmingle.com' + dest + '"').encode() in article
        elif kind == "server":
            assert (
                status == 200
                and not dest
                and b"<!DOCTYPE" not in body
                and ET.fromstring(body).tag == "rss"
            )
        elif kind == "robots":
            assert path.startswith("/wp-admin/") and status in (403, 404) and not dest
        else:
            assert kind == "missing" and status == row["status"] and status in (404, 410) and not dest
        seen[(kind, status)] += 1
    return seen


def read(name):
    file = ROOT / name
    assert file.resolve() == file and file.is_file() and file.stat().st_size < 5000000
    return json.loads(file.read_bytes())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("capture", help="Local evidence suffix, numeric only")
    args = p.parse_args()
    if not re.fullmatch("[0-9]{2,8}", args.capture):
        p.error("Invalid capture")
    build = revision()
    data = read("issue-paths-" + args.capture + ".json")
    moves = read("redirects-wordpress-" + args.capture + ".json")
    assert data and moves
    counts = verify(data, moves)
    assert revision() == build
    print(
        "Checked",
        len(data),
        "cases",
        dict(counts),
        "redacted query strings",
        sum(r["omitted"] for r in data),
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Enable assertions")
    try:
        main()
    except Exception as e:
        sys.exit("Coverage review required: " + type(e).__name__)
