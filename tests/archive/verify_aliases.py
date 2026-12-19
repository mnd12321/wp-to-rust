"""Check the original 301 pairs without contacting any external service."""

import argparse
from pathlib import Path
import re
import sys

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from aliases import aliases
from media_http import get


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("port", type=int, choices=[4280, 4281])
    port = cli.parse_args().port
    rows = aliases()
    count = 0
    for row in rows:
        path, to = row["path"], row["canonical"]
        for suffix, target in [
            ("", ""),
            ("amp/", "?amp=1"),
            ("?amp=1", "?amp=1"),
            ("?utm_source=sample&redirect=drop", "?utm_source=sample"),
        ]:
            assert get(path + suffix, 301, port=port)[1]["location"] == to + target
            count += 1
        if "%" in path:
            alt = re.sub("%[a-f0-9]{2}", lambda m: m[0].upper(), path)
            assert get(alt, 301, port=port)[1]["location"] == to
            count += 1
        body = get(to, port=port)[0]
        assert ('rel="canonical" href="https://econmingle.com' + to + '"').encode() in body
    print(
        len(rows),
        "verified slug and section histories,",
        count,
        "redirect requests and canonical destinations OK",
    )


if __name__ == "__main__":
    main()
