"""Verify the privately deployed logo and attribution against saved public sources."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from catalog import encode_route
from channel_check import render
from media_http import get, media_response
from publisher import identity
from publisher_check import verify_page
from target import Target


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    t = Target("vultr")
    data, n = identity()
    assert json.loads(t.sql("SELECT profile FROM publisher_identity WHERE singleton")) == data
    key, wire = encode_route(data["logo"].removeprefix("/wp-content/uploads/"))
    assert key.hex() == data["key"]
    digest = t.sql(
        "SELECT sha256 FROM wp_image_routes JOIN media_objects USING(object_key) JOIN publisher_identity ON path_hash=logo_key WHERE singleton"
    ).strip()
    body, h = get(wire, port=4280)
    assert (
        hashlib.sha256(body).hexdigest() == digest and media_response(wire, 4280) == '"' + digest + '"'
    )
    assert h["content-type"] == "image/jpeg" and body.startswith(b"\xff\xd8")
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            "mjpeg",
            "-i",
            "pipe:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
        ],
        input=body,
        capture_output=True,
        check=True,
        timeout=8,
    )
    [logo] = json.loads(probe.stdout)["streams"]
    assert (logo["width"], logo["height"]) == (512, 512)
    payload = render(t)
    for names, kind in [
        (("home", "ampHome"), "home"),
        (("article", "amp"), "story"),
        (("author", "ampAuthor"), "profile"),
    ]:
        for name in names:
            verify_page(payload[name], data, kind)
    assert len(payload["info"]) == 12
    for item in payload["info"].values():
        verify_page(item, data, "info")
    paths = t.sql("SELECT path FROM reader_authors ORDER BY path").splitlines()
    assert len(paths) == len(set(paths)) == 11 and all(x.startswith("/author/") for x in paths)
    for path in ["/", *paths]:
        for suffix in ("", "?amp=1"):
            doc, _ = get(quote(path, safe="/%-._~") + suffix, port=4280)
            verify_page(doc.decode(), data, "home" if path == "/" else "profile")
    print(n, "sources, publisher logo bytes, 512px dimensions, 18 release and 24 private documents OK")


if __name__ == "__main__":
    main()
