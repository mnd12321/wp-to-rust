"""Read-only checks for the original gallery, fixed PNGs and external image boundaries."""

import argparse
import json
import subprocess
import sys
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from figures import prepare
from media_http import get, media_response
from publication import ARCHIVE, ORIGIN, posts
from target import Target


class Photos(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.figures = []
        self.figure = False
        self.caption = False
        self.feed(body)
        self.close()
        assert not self.figure

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if tag == "figure" and attrs.get("class") == "preserved-photo":
            self.figure = True
            self.figures.append(dict(caption=""))
        elif self.figure:
            if tag == "figcaption":
                self.caption = True
            elif tag in ("a", "img", "amp-img"):
                assert "tag" not in self.figures[-1]
                self.figures[-1].update(tag=tag, attrs=attrs)
            else:
                raise AssertionError("Unexpected tag in preserved figure")

    def handle_endtag(self, tag):
        if tag == "figure":
            self.figure = False
        if tag == "figcaption":
            self.caption = False

    def handle_data(self, text):
        if self.caption:
            self.figures[-1]["caption"] += text


def compare(html, parts, amp, release):
    expected = [v for v in parts if v["type"] == "photo"]
    for item, actual in zip(expected, Photos(html).figures, strict=True):
        assert actual["caption"] == item["caption"]
        attrs = actual["attrs"]
        if "observed" in item and not release:
            assert actual["tag"] == "a" and attrs["href"] == item["original"]
            assert "noreferrer" in attrs["rel"]
        else:
            assert actual["tag"] == ("amp-img" if amp else "img")
            assert attrs["src"] == item["src"] and attrs["alt"] == item["alt"]
            assert [int(attrs[k]) for k in ["width", "height"]] == [item["width"], item["height"]]
    if not release:
        assert 'src="https://car.withnews.kr' not in html


def main(target):
    connection = Target(target)
    port = 4280 if target == "vultr" else 4281
    inventory = defaultdict(list)
    for row in sorted(prepare(), key=lambda r: (r["article"], r["number"])):
        inventory[row["article"]].extend(row["parts"])
    paths = {p["id"]: p["path"] for p in posts() if p["id"] in inventory}
    for pair in json.loads((ARCHIVE / "verified-scaled-pairs.json").read_bytes()):
        url = pair["url"].removeprefix(ORIGIN)
        scaled = "/wp-content/uploads/" + pair["source"]
        assert get(scaled, port=port)[0] == get(url, port=port)[0]
        assert media_response(url, port) == media_response(scaled, port)
    proof = subprocess.run(
        connection.command(
            ["site/ops/compose.sh", "exec", "-T", "site", "/app/server", "--figure-proof"]
        ),
        cwd=BASE,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=100,
    )
    assert proof.returncode == 0
    samples = []
    seen = set()
    for r in map(json.loads, proof.stdout.splitlines()):
        ident = r["id"]
        assert ident in inventory and ident not in seen and r["live"] == 1
        seen.add(ident)
        for amp in (False, True):
            release = r["amp" if amp else "html"]
            private = get(paths[ident] + ("?amp=1" if amp else ""), port=port)[0].decode()
            compare(release, inventory[ident], amp, True)
            compare(private, inventory[ident], amp, False)
            if amp:
                samples.extend([release, private])
    assert seen == set(inventory)
    subprocess.run(
        ["node", "tests/amp/info.mjs"],
        cwd=BASE,
        input=json.dumps(samples, ensure_ascii=False).encode(),
        check=True,
        timeout=100,
    )
    print(
        len(seen),
        "articles in four render modes. Original photo addresses, dimensions, captions and two PNG repairs OK",
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser()
    cli.add_argument("target", choices=["disposable", "vultr"])
    main(cli.parse_args().target)
