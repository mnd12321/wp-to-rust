"""Compare original video elements, rendered players, AMP, structured metadata and media ranges."""

import argparse
import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as XML

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from channel_check import render
from media_http import get, media_response
from reader_check import Markup
from target import Target
from videos import ORIGIN, SAVED, extract


def fingerprint(el):
    return el.tag, el.attrib, (el.text or "").strip(), [fingerprint(child) for child in el]


def reference_video_map(root):
    # Only reorder the archived WordPress fields to the video 1.1 XSD sequence.
    # Keep row order, repeated tags, links and attributes exact on the wire.
    namespace = "{http://www.google.com/schemas/sitemap-video/1.1}"
    order = (
        "thumbnail_loc title description content_loc player_loc duration "
        "publication_date tag family_friendly uploader"
    ).split()
    rank = {namespace + key: n for n, key in enumerate(order)}
    for video in root.iter(namespace + "video"):
        video[:] = sorted(video, key=lambda child: rank[child.tag])
    return fingerprint(root)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["disposable", "vultr"])
    args = parser.parse_args()
    t = Target(args.target)
    port = 4280 if args.target == "vultr" else 4281
    data, mp4 = extract()
    raw, h = get("/video-sitemap.xml", port=port)
    get("/video-sitemap.xml", 304, port=port, **{"If-None-Match": h["etag"]})
    assert fingerprint(XML.fromstring(raw)) == reference_video_map(
        XML.parse(SAVED / "video-sitemap.xml").getroot()
    )

    def last(root):
        (value,) = [
            e.findtext("{*}lastmod")
            for e in root
            if e.findtext("{*}loc") == ORIGIN + "/video-sitemap.xml"
        ]
        return value

    assert last(XML.fromstring(get("/sitemap_index.xml", port=port)[0])) == last(
        XML.parse(SAVED / "sitemap_index.xml").getroot()
    )
    path = data["file"]["path"]
    body, head = get(path, port=port)
    assert body == mp4 and head["content-type"] == "video/mp4"
    assert media_response(path, port).strip('"') == sha256(body).hexdigest()
    release = render(t)["videos"]
    assert len(release) == 6
    samples = []
    for v in data["videos"]:
        item = v["info"]
        poster = quote(item["poster"], safe="/%")
        thumb, head = get(poster, port=port)
        assert sha256(thumb).hexdigest() == head["etag"].strip('"')
        for amp in (False, True):
            url = v["path"] + ("?amp=1" if amp else "")
            for code, public in [(release[url], True), (get(url, port=port)[0].decode(), False)]:
                page = Markup(code)
                assert page.one("link", rel="canonical")["href"] == ORIGIN + v["path"]
                (info,) = [x for x in page.structured if x["@type"] == "VideoObject"]
                assert info["thumbnailUrl"] == ORIGIN + item["poster"] and info["name"] == item["title"]
                assert info["description"] == item["description"]
                assert info["duration"] == f"PT{item['duration']}S"
                assert page.one("figure", **{"class": "clip"})
                if amp:
                    samples.append(code)
                if v["file"]:
                    assert info["contentUrl"] == item["link"]
                    name = "amp-video" if amp else "video"
                    assert "controls" in page.one(name, poster=item["poster"])
                    assert page.one("source", src=path, type="video/mp4")
                else:
                    assert info["embedUrl"] == item["link"] and info["uploadDate"] == item["date"]
                    if amp and public:
                        assert page.one("amp-youtube")["data-videoid"] == item["link"].rsplit("/", 1)[1]
                    elif public:
                        assert page.one("iframe", src=item["link"])
                    else:
                        assert not page.all("iframe") and not page.all("amp-youtube")
                        assert 'custom-element="amp-youtube"' not in code
                        assert page.one("amp-img" if amp else "img", alt=item["title"], src=item["poster"])
    print("3 matching video sitemap entries, structured data, player bindings and exact ranged MP4 OK")
    subprocess.run(
        ["node", "tests/amp/info.mjs"],
        cwd=BASE,
        input=json.dumps(samples, ensure_ascii=False).encode(),
        check=True,
        timeout=60,
    )
    subprocess.run(
        ["node", "tests/browser/videos.mjs", str(port)],
        cwd=BASE,
        input=json.dumps([v["path"] for v in data["videos"]]).encode(),
        check=True,
        timeout=80,
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O")
    main()
