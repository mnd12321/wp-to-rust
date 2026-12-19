"""Reader-facing SSR contracts. --sample is GET-only against the private tunnel."""

import argparse
import json
import re
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit

from http_check import check, png, req, upload
from media_http import get

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.html = html
        self.feed(html)
        self.structured = [
            json.loads(x)
            for x in re.findall('<script type="application/ld[+]json">(.*?)</script>', html, re.S)
        ]

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def all(self, tag, **match):
        return [t for n, t in self.tags if n == tag and all(t.get(k) == v for k, v in match.items())]

    def one(self, tag, **match):
        results = self.all(tag, **match)
        assert len(results) == 1, (tag, match, len(results))
        return results[0]

    def basic(self):
        assert self.one("html").get("lang") == "ko"
        assert "noindex" in self.one("meta", name="robots")["content"]
        assert len(self.all("h1")) == 1
        images = self.all("img") + self.all("amp-img")
        for attrs in images:
            assert "alt" in attrs and int(attrs["width"]) > 0 and int(attrs["height"]) > 0
        if images:
            assert images[0].get("loading") != "lazy"
        assert not any(
            h.get("href", "").startswith(("http:", "https:"))
            for h in self.all("a")
            if h.get("class") == "card"
        )

    def stories(self):
        return [attrs["href"] for attrs in self.all("a") if "data-story" in attrs]


def page(path, port=4281, expected=200):
    result = Markup(get(path, expected, port=port)[0].decode())
    result.basic()
    return result


def pair(path, port):
    a = page(path, port)
    b = page(path + "?amp=1", port)
    canonical = "https://econmingle.com" + path
    assert a.one("link", rel="amphtml")["href"] == canonical + "?amp=1"
    assert not b.all("link", rel="amphtml") and " amp" in b.html
    assert not b.all("button") and not b.all("form") and not b.all("img")
    for item in (a, b):
        assert item.one("link", rel="canonical")["href"] == canonical
        assert item.one("meta", property="og:url")["content"] == canonical
        assert item.structured[0]["@type"] == "NewsArticle"
        assert item.one("div", **{"class": "copy"})["id"].startswith("more-")
        assert item.structured[0]["mainEntityOfPage"]["url"] == canonical
        assert item.structured[0]["mainEntityOfPage"]["@id"] == canonical + "#webpage"
        assert item.structured[0]["@id"] == canonical + "#richSnippet"
        assert item.structured[0]["datePublished"].endswith("+09:00")
        assert item.structured[0]["dateModified"].endswith("+09:00")
        assert any(s["@type"] == "BreadcrumbList" for s in item.structured)
        assert path not in item.stories()
        assert len(set(item.stories())) == len(item.stories())
        assert item.all("a", href="/")
    assert a.structured == b.structured
    assert a.all("meta", property="og:image") == b.all("meta", property="og:image")
    assert a.all("button", id="copy-link")
    assert a.all("script", src="/static/reader.js")
    return a


def home(port):
    start = page("/", port)
    assert start.one("link", rel="canonical")["href"] == "https://econmingle.com/"
    assert start.one("form", role="search")["action"] == "/"
    assert start.one("input", type="search")["name"] == "s"
    assert len(start.stories()) == len(set(start.stories())) == 10
    for href in ("/category/economy/", "/category/car/", "/feed/"):
        assert start.all("a", href=href)
    first = pair(start.stories()[0], port)
    assert first.stories()
    for href in ["/?s=zzzz-9999-test-not-a-title", "/?s=%20", "/page/5000/"]:
        missing = page(href, port, 404)
        assert not missing.all("link", rel="canonical")
    return start


def synthetic():
    target = Target("disposable")
    photo = upload(png(175))["id"]
    target.sql(
        "INSERT INTO reader_authors(path,byline,summary,desk) VALUES ('/author/check-beat/','테스트 기자','취재 분야 소개','산업');"
    )
    published = []
    for n in range(12):
        doc = dict(
            title=f"시험게시물 {n} & <현장>",
            slug=f"reporting-{n}",
            category="finance",
            tags=["심층 분석", "연구&산업"],
            author="테스트 기자",
            featured=photo,
            blocks=[
                dict(kind="image", asset=photo, alt="사진"),
                dict(kind="paragraph", html="청년 <b>고용시장</b>과 정책 " + str(n)),
            ],
        )
        published.append(check("POST", "/api/articles", req(doc, "publish")))
    # A literal hyphen and a space in two tags may identify different archives.
    # Test with an explicit mapping for one form and a fallback for the other.
    other_doc = dict(
        doc,
        title="대체 기사",
        category="news",
        author="검수",
        tags=["심층-분석"],
        slug="hyphen-only",
        blocks=[dict(kind="paragraph", html="문단")],
    )
    target.sql("INSERT INTO reader_tags(slug,name) VALUES ('existing-2020','심층 분석')")
    private = dict(doc, title="미공개 단독 제목", slug="hidden-piece")
    check("POST", "/api/articles", req(private))
    check("POST", "/api/articles", req(dict(doc, title="발행 후 편집중"), "save", published[-1]))
    for field in ["미공개 단독 제목", "발행 후 편집중"]:
        drafts = check("GET", "/api/articles?q=" + quote(field))
        assert drafts["total"] == 1 and drafts["items"][0]["title"] == field
    for value in ["%", "_", "\\", "sourceKey", "고용시장"]:
        assert check("GET", "/api/articles?q=" + quote(value))["total"] == 0
    for tag in ["심층 분석", unicodedata.normalize("NFD", "심층 분석")]:
        found = check("GET", "/api/articles?q=" + quote(tag) + "&status=published")
        assert found["total"] == 12 and found["items"][0]["title"] == "발행 후 편집중"
    # A page beyond the result set must still show the same authorized counts and authors.
    listing = "/api/articles?author=" + quote(doc["author"]) + "&category=finance&status=published"
    visible = check("GET", listing)
    assert visible["total"] == len(visible["items"]) == len(published)
    assert all(item["author"] == doc["author"] for item in visible["items"])
    for url, count in [(listing + "&page=99", len(published)), (listing + "&q=missing-keyword", 0)]:
        empty = check("GET", url)
        assert empty["items"] == [] and empty["total"] == count
        assert empty["authors"] == visible["authors"] and empty["counts"] == visible["counts"]
    start = home(4281)
    for route in (
        "/",
        "/category/finance/",
        "/tag/existing-2020/",
        "/author/check-beat/",
        "/?s=" + quote("고용시장"),
    ):
        normal = page(route)
        alt = normal.one("link", rel="amphtml")["href"]
        assert alt.startswith("https://econmingle.com/") and alt.endswith("amp=1")
        mobile = page(alt.removeprefix("https://econmingle.com"))
        assert not mobile.all("link", rel="amphtml") and not mobile.all("img") and mobile.all("amp-img")
        assert mobile.stories() == normal.stories()
        for edition in [normal, mobile]:
            assert edition.one("meta", name="twitter:site")["content"] == "@econmingle"
            assert edition.one("meta", name="twitter:card")["content"] == "summary_large_image"
            assert edition.one("meta", name="theme-color")["content"] == "#0b2536"
            assert (
                edition.one("meta", property="og:title")["content"]
                == edition.one("meta", name="twitter:title")["content"]
            )
            feeds = {r["href"] for r in edition.all("link", rel="alternate", type="application/rss+xml")}
            root = "https://econmingle.com"
            assert {root + "/feed/", root + "/comments/feed/"} <= feeds
            if route.startswith("/?s="):
                assert root + "/search/" + quote("고용시장") + "/feed/rss2/" in feeds
            elif route != "/":
                assert root + route + "feed/" in feeds
                field = "twitter:data2" if route.startswith("/author/") else "twitter:data1"
                assert edition.one("meta", name=field)["content"] == "12"
        assert mobile.one("link", rel="canonical")["href"] == alt.removesuffix("?amp=1").removesuffix(
            "&amp=1"
        )
    from xml.etree import ElementTree as XML

    for prefix in (
        "/category/finance",
        "/author/check-beat",
        "/tag/existing-2020",
        "/tag/" + quote("연구&산업"),
    ):
        url = prefix + "/feed/"
        assert check("GET", url[:-1], status=301) == url
        rss = XML.fromstring(check("GET", url))
        assert [n.findtext("link") for n in rss.findall("channel/item")] == [
            "https://econmingle.com" + p["livePath"] for p in published[::-1]
        ]
        atom = XML.fromstring(check("GET", url + "atom/"))
        assert len(atom.findall("{*}entry")) == 12
    for query in ["고용시장", "연구&산업", "청년 고용시장"]:
        path = "/search/" + quote(query) + "/feed/rss2/"
        assert check("GET", path[:-1], status=301) == path
        rss = XML.fromstring(check("GET", path))
        assert [i.findtext("link") for i in rss.findall("channel/item")] == [
            "https://econmingle.com" + p["livePath"] for p in published[::-1]
        ]
        assert len(XML.fromstring(check("GET", path.replace("rss2", "atom"))).findall("{*}entry")) == 12
    for bad in ["%2F", "%00", "%2E%2E", "%FF", "%20", "x" * 101]:
        check("GET", "/search/" + bad + "/feed/rss2/", status=404)
    check("GET", "/tag/never-existed/feed/", status=404)
    print("Category, author and Korean tag RSS/Atom feeds OK")
    assert start.stories() == [p["livePath"] for p in published[::-1][:10]]
    for href in [
        "/category/finance/",
        "/?s=" + quote("고용시장"),
        "/?s=" + quote("시장"),
        "/?s=" + quote(unicodedata.normalize("NFD", "청년")),
        "/?s=" + quote("용"),
        "/tag/" + quote("심층-분석") + "/",
        "/author/check-beat/",
    ]:
        section = page(href)
        assert section.stories() == start.stories()
        assert "발행 후 편집중" not in section.html and "미공개 단독 제목" not in section.html
        if href.startswith("/author/"):
            assert section.one("link", rel="canonical")["href"] == "https://econmingle.com" + href
            assert section.structured[0]["@type"] == "ProfilePage" and "취재 분야 소개" in section.html
        else:
            assert not section.all("link", rel="canonical")
        more = section.one("a", rel="next")["href"]
        assert page(more).stories() == [p["livePath"] for p in published[:2][::-1]]
    for needle in ["발행 후 편집중", "미공개 단독 제목", "sourceKey", "%", "_", "<script>"]:
        doc404 = page("/?s=" + quote(needle), expected=404)
        assert "<script>" not in doc404.html
    before = pair(published[-1]["livePath"], 4281)
    assert before.all("a", href="/author/check-beat/")
    assert before.structured[0]["author"]["url"] == "https://econmingle.com/author/check-beat/"
    tags = [a["href"] for a in before.all("a") if a.get("href", "").startswith("/tag/")]
    assert len(tags) == 2
    for path in tags:
        assert not urlsplit(path).query
        assert published[-1]["livePath"] in page(path).stories()
    assert "/tag/existing-2020/" in tags
    inserted = check("POST", "/api/articles", req(other_doc, "publish"))
    other = page(inserted["livePath"])
    exact = other.one("a", rel="tag")["href"]
    assert page(exact).stories() == [inserted["livePath"]]
    assert inserted["livePath"] not in page("/tag/existing-2020/").stories()
    assert len(before.stories()) >= 3
    assert "발행 후 편집중" not in before.html
    assert (
        target.sql(
            "SELECT count(*) FROM reader_index i FULL JOIN published p ON p.id=i.id AND p.live=i.live WHERE i.id IS NULL OR p.id IS NULL;"
        )
        == "0"
    )
    print("SSR, article/AMP pairs, author, text-only search, tags, pagination and draft isolation OK")


def sample(port, directory=False):
    start = home(port)
    authors = set()
    tags = set()
    for href in start.stories():
        a = pair(href, port)
        for other in a.stories():
            assert other in start.stories()
        if directory:
            profile = a.one("a", rel="author")["href"]
            authors.add(profile)
            assert profile.startswith("/author/")
            assert href in page(profile, port).stories()
            for link in a.all("a", rel="tag"):
                url = link["href"]
                tags.add(url)
                assert href in page(url, port).stories()
        image = a.one("meta", property="og:image")["content"]
        assert image.startswith("https://econmingle.com/wp-content/uploads/")
        assert get(urlsplit(image).path, port=port, method="HEAD")[1]["content-type"].startswith(
            "image/"
        )
    assert get("/static/reader.js", port=port)[1]["content-type"].split(";")[0] in (
        "application/javascript",
        "text/javascript",
    )
    if directory:
        print(len(authors), "authors and", len(tags), "unique tag paths tested")
    print("Reader home, canonical/AMP/structured pairs, related links and featured photos OK")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--sample", type=int, choices=[4280, 4281])
    args.add_argument("--directory", action="store_true")
    options = args.parse_args()
    port = options.sample
    if port:
        sample(port, options.directory)
    else:
        synthetic()
