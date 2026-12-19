"""Compare the four frozen exceptions using the private HTTP gateway."""

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from artifacts import inventory
from media_http import get, media_response


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("port", type=int, choices=[4280, 4281])
    port = cli.parse_args().port
    assert __debug__
    for record in inventory():
        path = record["path"]
        data, headers = get(path, port=port)
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["content-type"] == record["mime"] and data == bytes.fromhex(record["data"])
        assert headers["etag"] == '"' + record["sha"] + '"'
        if data:
            assert "sandbox" in headers["content-security-policy"]
            assert "default-src 'none'" in headers["content-security-policy"]
            assert headers["x-frame-options"] == "DENY"
            media_response(path, port)
        else:
            assert get(path, method="HEAD", port=port)[1]["content-length"] == "0"
            get(path, 304, port=port, **{"If-None-Match": headers["etag"]})
            for spec in ["bytes=0-", "bytes=-1"]:
                assert get(path, 416, port=port, Range=spec)[1]["content-range"] == "bytes */0"
    print(
        "Three sandboxed icons and original zero-byte response match source bytes, HTTP metadata and range handling"
    )


if __name__ == "__main__":
    main()
