"""Publisher and article attribution. Use synthetic values only on a disposable DB."""

import hashlib
import struct
import sys
import zlib
from pathlib import Path
from urllib.parse import urlsplit

from channel_check import render
from media_http import get
from reader_check import Markup

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from ingest import Record, apply, commit, stage
from target import Target, TransferError

ROOT = "https://econmingle.com"


def verify_page(page, data, kind):
    assert "gravatar" not in page
    verify_nodes(Markup(page).structured, data, kind)


def verify_nodes(ld, data, kind):
    node = ld[0]
    if kind == "info":
        node = next(t for t in node["@graph"] if t["@type"] == "WebSite")
    if kind == "story":
        author = node["author"]
        assert author["worksFor"] == {"@id": ROOT + "/#organization"}
        assert not any(k in author for k in ["email", "gender", "address", "image"])
        assert node["copyrightYear"] == int(node["datePublished"][:4])
        assert node["isPartOf"] == {"@id": node["mainEntityOfPage"]["@id"]}
        assert node["copyrightHolder"] == {"@id": ROOT + "/#organization"}
        org = node["publisher"]
    elif kind == "profile":
        assert node["@type"] == "ProfilePage" and node["mainEntity"]["@type"] == "Person"
        assert node["mainEntity"]["worksFor"] == {"@id": ROOT + "/#organization"}
        assert node["mainEntity"]["@id"] == node["mainEntity"]["url"]
        assert node["@id"] == node["url"] + "#webpage"
        assert node["breadcrumb"]["@id"] == ld[1]["@id"]
        org = node["isPartOf"]["publisher"]
    else:
        assert node["@type"] == "WebSite" and node["alternateName"] == node["name"]
        if kind == "home":
            assert node["potentialAction"]["target"] == ROOT + "/?s={search_term_string}"
            assert ld[1]["@type"] == "CollectionPage" and ld[1]["isPartOf"] == {"@id": node["@id"]}
        org = node["publisher"]
    assert org["@id"] == ROOT + "/#organization" and org["legalName"] == data["legal"]
    assert org["logo"]["url"] == org["logo"]["contentUrl"] == ROOT + data["logo"]
    assert org["logo"]["width"] == org["logo"]["height"] == 512
    assert org["sameAs"] == data["links"] and org["email"] == data["email"]
    assert org["contactPoint"][0]["telephone"] == data["phone"]
    assert org["location"]["@id"] == ROOT + "/#place"
    assert (
        org["location"]["address"] == org["address"]
        and org["address"]["streetAddress"] == data["street"]
    )
    for k in ("latitude", "longitude"):
        assert float(org["location"]["geo"][k]) == float(data[k])
    assert urlsplit(org["location"]["hasMap"]).hostname == "www.google.com"
    assert org["address"]["addressLocality"] == data["city"]
    assert org["address"]["addressRegion"] == data["region"]
    assert org["address"]["postalCode"] == data["postal"]
    assert org["address"]["addressCountry"] == data["country"]


def sample():
    def part(k, s):
        return struct.pack(">I", len(s)) + k + s + struct.pack(">I", zlib.crc32(k + s))

    png = (
        b"\x89PNG\r\n\x1a\n"
        + part(b"IHDR", struct.pack(">2I5B", 512, 512, 8, 2, 0, 0, 0))
        + part(b"IDAT", zlib.compress((b"\0" + b"\x21\x45\x87" * 512) * 512))
        + part(b"IEND", b"")
    )
    name = "2024/12/테스트-브랜드.png"
    logo = Record.create(
        name, hashlib.sha256(png).hexdigest(), len(png), "image/png", [[7860, "full", 512, 512]]
    )
    sample = dict(
        logo="/wp-content/uploads/" + name,
        key=logo.fingerprint,
        legal="시험 매체",
        phone="+82-0000000000",
        email="example" + "@econmingle.com",
        city="서울",
        region="서울",
        street="도로명",
        postal="00000",
        country="KR",
        latitude="37.00",
        longitude="127.00",
        links=[
            "https://" + v
            for v in (
                "www.linkedin.com/company/example",
                "www.facebook.com/profile.php?id=0",
                "www.pinterest.co.kr/example",
                "twitter.com/example",
            )
        ],
    )
    target = Target("disposable")

    def refuse(value):
        try:
            apply(target, "publisher.sql", [value])
        except TransferError:
            return
        raise AssertionError("Unexpected publisher data accepted")

    refuse(sample)
    stage(target, [logo], lambda r: png)
    commit(target, [logo])
    refuse(dict(sample, logo=sample["logo"].replace("테스트", "다른")))
    refuse(dict(sample, street="<script>"))
    assert apply(target, "publisher.sql", [sample]) == 1
    assert apply(target, "publisher.sql", [sample]) == 0
    refuse(dict(sample, legal="다른 매체"))
    assert get(logo.path)[0] == png
    result = render(target)
    for key, kind in (
        ("article", "story"),
        ("amp", "story"),
        ("home", "home"),
        ("ampHome", "home"),
        ("author", "profile"),
        ("ampAuthor", "profile"),
    ):
        verify_page(result[key], sample, kind)
    print("Logo identity, attribution, social profiles, location and publisher in six projections OK")


if __name__ == "__main__":
    sample()
