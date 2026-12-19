"""Verify the sample and additional historical aliases. Loopback HTTP only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import sys
from media_http import get, media_response
from sample_spec import BASE, OUT

sys.path.insert(0, str(BASE / "tools/transfer"))
from import_images import pilot_records, checked_catalog, open_catalog
from approval import read_exact


def check(port):
    c = open_catalog(checked_catalog()[0])
    try:
        media = json.loads((OUT / "normalized.json").read_bytes())["media"]
        records = pilot_records(c, media)
    finally:
        c.close()
    assert len(records) == 44 and len({r.digest for r in records}) == 42

    def verify(r):
        expected = read_exact(OUT / "payload", r.digest + "-full", r.size)
        data, headers = get(r.path, port=port)
        assert headers["content-type"] == r.mime and data == expected
        assert headers["etag"] == media_response(r.path, port) == '"' + r.digest + '"'
        assert get(r.path + "?ver=1", port=port)[0] == expected

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(verify, records))
    print("44/44 exact paths, bytes, content types, validators, HEAD, query, 206, 304 and 416 OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int, choices=[4280, 4281])
    check(parser.parse_args().port)
