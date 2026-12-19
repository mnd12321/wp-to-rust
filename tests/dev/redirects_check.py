"""Only in the isolated integration project. Never issue a request outside loopback."""

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from urllib.parse import quote

from http_check import check, req

API = "/api/redirects"


def main():
    assert __debug__ and os.environ.get("ECON_LOOP_PORT") == "4281"
    serial = uuid.uuid4().hex[:12]
    suffix = "migration-" + serial
    label = "주소 점검 " + serial
    doc = dict(
        title=label,
        author="테스트",
        category="economy",
        slug=suffix,
        tags=["검수"],
        blocks=[dict(kind="paragraph", html="주소 시험")],
    )

    def story(d, action="publish", article=None):
        return check("POST", "/api/articles", req(d, action, article))

    def post(**data):
        status = data.pop("status", 200)
        return check("POST", API, data, status)

    def inspect(source):
        return post(action="inspect", source=source)

    def probe(path, status=404):
        c = HTTPConnection("127.0.0.1", 4281, timeout=8)
        try:
            c.request("GET", path)
            r = c.getresponse()
            r.read()
            assert r.status == status and r.getheader("location") is None
            assert "no-store" in r.getheader("cache-control", "")
        finally:
            c.close()

    current = story(doc)
    dest = current["livePath"]
    ident = current["id"]
    work = story(dict(doc, title="초안 " + serial, slug=suffix + "-work"), "save")
    source = "/news/" + suffix + "/"
    probe(source + "?email=private-marker&next=%2Fsecret%2F")
    probe(source[:-1])
    assert inspect(source)["visits"]["missing"] == 2
    report = check("GET", API + "?q=" + serial)
    assert [row["id"] for row in report["targets"]] == [ident]
    assert len(report["fixed"]) == 2 and report["gone"] == 4
    assert "private-marker" not in json.dumps(report) and source not in json.dumps(report)
    assert label == report["targets"][0]["title"]

    def save(uri=source, article=ident, version=0, status=200):
        return post(action="save", source=uri, article=article, version=version, status=status)

    for p in [
        "/",
        "/news/",
        "/api/articles/",
        "/news/feed/",
        "/news/amp/",
        "/wp-content/uploads/name.png",
        "/news/a.html",
        "/news/b/amp/",
        "/news/%2f/",
        "/news/%0a/",
        "/news/../",
        "/news//",
        "/news/이 름/",
        "/news/abc?x=y",
        "/news/x#part",
        "/news/abc\\def",
        "//news/test/",
        "/sitemap_index.xml",
        "/ads.txt",
        "https://example.invalid/news/test/",
        "/entertainment/namjin-past-news/",
        "/realestate/lotto-apartment-in-dontan-old/",
        "/uncategorized/highest-number-of-recalls-ever-this-year/",
    ]:
        save(p, status=422)
    save(dest, status=409)
    save(dest[:-1], status=409)
    save(article=work["id"], status=422)
    save(article=-1, status=422)
    check("POST", API, dict(action="save", source=source, article=ident, version=0), 403, {})
    post(action="save", source=source, article=ident, version=0, target="//other.invalid", status=422)
    with ThreadPoolExecutor(3) as pool:
        writes = list(pool.map(lambda _: save(status=(200, 409)), range(3)))
    assert sum(v.get("version") == 1 for v in writes) == 1
    assert check("GET", source, status=301) == dest
    assert (
        check("GET", source[:-1] + "?amp=1&utm_source=local&secret=x", status=301)
        == dest + "?amp=1&utm_source=local"
    )
    assert check("GET", source + "amp/", status=301) == dest + "?amp=1"
    probe(source + "comment-page-1/")
    probe(source + "feed/")
    stats = inspect(source)
    assert stats["visits"]["moved"] == 3 and stats["visits"]["missing"] == 2
    save(version=1, status=409)
    revised = dict(doc, slug=suffix + "-new")
    current = story(revised, "publish", current)
    now = current["livePath"]
    assert dest != now and check("GET", source, status=301) == now
    assert check("GET", dest, status=301) == now
    save(dest, status=409)
    current = story(revised, "unpublish", current)
    probe(source)
    probe(source + "?amp=1")
    assert inspect(source)["rule"]["state"] == "withdrawn"
    assert inspect(source)["rule"]["target"] is None
    current = story(doc, "publish", current)
    assert check("GET", source, status=301) == dest and check("GET", now, status=301) == dest
    post(action="disable", source=source, version=0, status=409)
    assert post(action="disable", source=source, version=1)["version"] == 2
    probe(source)
    assert inspect(source)["rule"]["state"] == "disabled"
    assert save(version=2)["version"] == 3
    assert [x["version"] for x in inspect(source)["history"]] == [3, 2, 1]
    h = "/news/옛-" + serial + "/"
    encoded = quote(h)
    lower = encoded.lower()
    assert save(h)["version"] == 1
    assert check("GET", encoded, status=301) == dest and check("GET", lower, status=301) == dest
    assert inspect(encoded)["visits"]["moved"] == 2
    save(encoded, status=409)
    # Editors may publish to a former manual address. Real paths always win,
    # even when the new owner subsequently withdraws the article.
    newdoc = dict(doc, title="주소 소유권 " + serial, slug=suffix, category="news")
    owner = story(newdoc)
    assert owner["livePath"] == source and newdoc["title"].encode() in check("GET", source)
    assert inspect(source)["rule"]["state"] == "occupied"
    save(version=3, status=409)
    story(newdoc, "unpublish", owner)
    probe(source)
    post(action="disable", source=source, version=3)
    probe("/entertainment/namjin-past-news/", 410)
    assert (
        check("GET", "/realestate/lotto-apartment-in-dontan-old/", status=301)
        == "/economy/lotto-apartment-in-dontan/"
    )
    assert (
        check("GET", "/uncategorized/highest-number-of-recalls-ever-this-year/", status=301)
        == "/car/highest-number-of-recalls-ever-this-year/"
    )
    # The two established prefix redirects also follow current publication state.
    fixed = "/realestate/lotto-apartment-in-dontan/?amp=1"
    legacy_doc = dict(doc, slug="lotto-apartment-in-dontan")
    legacy = story(legacy_doc)
    changed = dict(legacy_doc, slug=suffix + "-fixed")
    legacy = story(changed, "publish", legacy)
    assert check("GET", fixed, status=301) == legacy["livePath"] + "?amp=1"
    def fixed_rule():
        return next(r for r in check("GET", API)["fixed"] if fixed.startswith(r["prefix"]))

    assert fixed_rule()["target"] == legacy["livePath"]
    legacy = story(changed, "unpublish", legacy)
    probe(fixed)
    assert fixed_rule()["target"] is None
    story(legacy_doc, "publish", legacy)
    check(
        "POST",
        "/api/articles",
        req(dict(doc, category="entertainment", slug="namjin-past-news"), "publish"),
        409,
    )
    final = check("GET", API)
    assert all(item["visits"]["moved"] >= 1 for item in final["fixed"])
    print(
        "Redirect collisions, query privacy, old slugs, one hop, withdrawn targets, concurrent editors and protected 410s OK"
    )


if __name__ == "__main__":
    main()
