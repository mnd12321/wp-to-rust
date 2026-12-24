"""Compare all saved policy, contact, about and KML entries against the private app."""

import argparse
import html
import json
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from channel_check import render
from channels import Page
from info import ARCHIVE, ORIGIN, PAGES, SAVED, extract
from media_http import get
from reader_check import Markup
from target import Target


def plain(raw):
    return "".join(html.unescape(re.sub("<[^>]*>", "", raw)).split())


def mapped(data):
    return [
        (p.findtext("{*}loc"), p.findtext("{*}lastmod"), [k.text for k in p.findall("{*}image/{*}loc")])
        for p in data
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=("disposable", "vultr"))
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    port = 4280 if args.target == "vultr" else 4281

    def fetch(path, status=200):
        return get(path, status=status, port=port)[0]

    def index(root):
        return {u.findtext("{*}loc"): u.findtext("{*}lastmod") for u in root}

    reference = index(ET.parse(SAVED / "sitemap_index.xml").getroot())
    current = index(ET.fromstring(fetch("/sitemap_index.xml")))
    for m in ("page-sitemap.xml", "local-sitemap.xml"):
        uri = ORIGIN + "/" + m
        assert reference[uri] == current[uri]
        assert mapped(ET.parse(SAVED / m).getroot()) == mapped(ET.fromstring(fetch("/" + m)))
    assert ET.tostring(ET.parse(SAVED / "loc.body").getroot()) == ET.tostring(
        ET.fromstring(fetch("/locations.kml"))
    )
    target = Target(args.target)
    projection = {} if args.local_only else render(target)["info"]
    if projection:
        assert len(projection) == 12
    originals = {
        p["path"]: p["body"] for p in json.loads((ARCHIVE / "confirmed-pages.json").read_text())
    }
    footer = Markup(fetch("/").decode())
    amps = []
    refs = set()
    evidence = extract()
    assert {x["path"] for x in evidence["pages"]} == set(PAGES)
    for row in evidence["pages"]:
        data = row["contents"]
        path = row["path"]
        footer.one("a", href=path)
        old = Page(ARCHIVE / "public" / ("page-" + sha256(path.encode()).hexdigest() + ".html"))
        expected = old.lookup("meta", "name", "robots")[0]["content"]
        for raw, suffix in [
            (path[:-1], ""),
            (path + "amp/", "?amp=1"),
            ("/?page_id=" + str(row["id"]), ""),
            ("/?p=" + str(row["id"]), ""),
            ("/index.php?p=" + str(row["id"]) + "&amp=1", "?amp=1"),
        ]:
            assert get(raw, status=301, port=port)[1]["location"] == path + suffix
        if row["image"]:
            refs.add(row["image"])
        refs.add(quote(data["meta"]["og:image"].removeprefix(ORIGIN), safe="/%"))
        for amp in (False, True):
            url = path + ("?amp=1" if amp else "")
            received = fetch(url).decode()
            private = Markup(received)
            assert "noindex" in private.one("meta", name="robots")["content"]
            for code in [received] + ([projection[url]] if projection else []):
                assert not re.search(
                    r"\[/?(?:rank_math\w*|fluentform|with_ad|econ_ad|aifaq_calculator)\b",
                    html.unescape(code),
                    re.I,
                ), "WordPress marker in information page"
                page = Markup(code)
                if code != received:
                    assert page.one("meta", name="robots")["content"] == expected
                    assert 'href="/desk' not in code
                assert page.one("link", rel="canonical")["href"] == ORIGIN + path
                assert page.one("link", rel="shortlink")["href"] == ORIGIN + "/?p=" + str(row["id"])
                assert page.one("meta", name="theme-color")["content"] == "#0b2536"
                feeds = [
                    p["href"]
                    for p in page.all("link", rel="alternate")
                    if p.get("type") == "application/rss+xml"
                ]
                assert sorted(feeds) == sorted([ORIGIN + "/feed/", ORIGIN + "/comments/feed/"])
                if not amp:
                    assert page.one("link", rel="amphtml")["href"] == ORIGIN + path + "?amp=1"
                else:
                    amps.append(code)
                    assert not page.all("link", rel="amphtml")
                assert (
                    html.unescape(re.search("<title>(.*?)</title>", code, re.DOTALL)[1]) == data["title"]
                )
                assert plain(re.search("<h1>(.*?)</h1>", code, re.DOTALL)[1]) == plain(data["title"])
                for key, value in data["meta"].items():
                    attr = "property" if key.startswith(("og:", "article:")) else "name"
                    assert page.one("meta", **{attr: key})["content"] == value
                assert len(page.all("meta", name="description")) == int(path != "/contact/")
                assert page.structured[0]["@graph"][-1]["url"] == ORIGIN + path
                rendered = code.split('<div class="policy">', 1)[1].split("</article>")[0]
                if path == "/contact/":
                    assert "fluentform" not in code
                    # This archived document consists exclusively of the form marker
                    # and a plugin token. Neither is reader-facing copy.
                    assert plain(originals[path]) == '[fluentformid="3"][rank_math_contact_info]'
                    if amp:
                        assert plain(rendered) == "문의양식열기"
                        assert '<a href="/contact/">문의 양식 열기</a>' in rendered
                    else:
                        assert rendered.count("<form ") == 1
                        assert rendered.count('id="contact-form"') == 1
                        residue = re.sub(
                            r"<form\b.*?</form>|<script\b.*?</script>", "", rendered, flags=re.DOTALL
                        )
                        assert not plain(residue), "Unexpected text outside the contact form"
                    assert not re.search(r"<p>\s*</p>", rendered)
                    if not amp:
                        assert "".join(data["consent"].split()) in plain(rendered)
                        assert all(
                            "required" in page.one(tag, name=attr)
                            for tag, attr in [
                                ("input", "name"),
                                ("input", "email"),
                                ("textarea", "message"),
                                ("input", "consent"),
                            ]
                        )
                else:
                    assert plain(rendered) == plain(originals[path]), "Visible text changed"
                if data["image"]:
                    photo = Markup(rendered).one("amp-img" if amp else "img", alt=data["image"]["alt"])
                    assert photo["src"] == data["image"]["src"]
                    refs.add(quote(photo["src"], safe="/%"))
    for ref in refs:
        assert ref.startswith("/wp-content/uploads/")
        raw, head = get(ref, port=port)
        assert sha256(raw).hexdigest() == head["etag"].strip('"')
    print(f"6 pages, 2 sitemap files, KML, legacy IDs, 6 AMP pairs and {len(refs)} media URLs verified")
    subprocess.run(
        ["node", "tests/amp/info.mjs"],
        input=json.dumps(amps, ensure_ascii=False).encode(),
        cwd=BASE,
        timeout=50,
        check=True,
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without -O")
    main()
