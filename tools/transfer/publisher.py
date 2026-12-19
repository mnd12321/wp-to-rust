"""Verify public publisher facts across the saved pages, never import account profiles."""

import argparse
import json
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

from catalog import encode_route
from channels import AMP, ARTICLES, LISTS, SAVED, one
from ingest import apply
from publication import ARCHIVE, require
from target import Target, TransferError

ORIGIN = "https://econmingle.com"
SOCIAL = {"www.facebook.com", "www.linkedin.com", "www.pinterest.co.kr", "twitter.com"}


def nodes(f):
    require(f.is_file() and not f.is_symlink(), "Missing public markup")
    raw = f.read_text()
    for item in re.findall(
        r"""<script [^<>]*type=["']application/ld\+json["'][^<>]*>(.+?)</script>""", raw, re.I | re.S
    ):
        value = json.loads(item)
        yield from value.get("@graph", [value])


def normalize(data):
    place = one(n for n in data if n.get("@type") == "Place")
    org = one(n for n in data if "NewsMediaOrganization" in n.get("@type", []))
    site = one(n for n in data if "WebSite" == n.get("@type"))
    require(
        site["@id"] == ORIGIN + "/#website"
        and site["name"] == site["alternateName"] == org["name"] == "이콘밍글",
        "Site identity mismatch",
    )
    require(
        org["@id"] == ORIGIN + "/#organization"
        and site["publisher"] == {"@id": org["@id"]}
        and org["url"].rstrip("/") == ORIGIN,
        "Publisher origin mismatch",
    )
    require(
        org["location"] == {"@id": place["@id"]}
        and place["@id"] == ORIGIN + "/#place"
        and place["address"] == org["address"],
        "Location differs",
    )
    address = org["address"]
    require(
        address["@type"] == "PostalAddress"
        and address["addressCountry"] in ("KR", "Republic of Korea", "South Korea"),
        "Unexpected country",
    )
    geo = place["geo"]
    require(
        geo["@type"] == "GeoCoordinates"
        and 33 <= float(geo["latitude"]) <= 39
        and 124 <= float(geo["longitude"]) <= 132,
        "Invalid coordinates",
    )
    maps = urlsplit(unescape(place["hasMap"]))
    require(
        maps.scheme == "https"
        and maps.netloc == "www.google.com"
        and maps.path == "/maps/search/"
        and parse_qs(maps.query) == {"api": ["1"], "query": [geo["latitude"] + "," + geo["longitude"]]},
        "Unresolved map",
    )
    logo = org["logo"]
    require(
        logo["url"] == logo["contentUrl"]
        and logo["caption"] == org["name"]
        and logo["@id"] == ORIGIN + "/#logo"
        and int(logo["width"]) == int(logo["height"]) == 512
        and logo["url"].startswith(ORIGIN + "/wp-content/uploads/"),
        "Unexpected publisher logo",
    )
    logo_path = logo["url"][len(ORIGIN) :]
    digest, wire = encode_route(logo_path.removeprefix("/wp-content/uploads/"))
    contact = one(org["contactPoint"])
    require(
        contact["@type"] == "ContactPoint" and contact["contactType"] == "customer support",
        "Unknown contact type",
    )
    require(
        re.fullmatch(r"[a-zA-Z0-9._+-]+@econmingle\.com", org["email"])
        and re.fullmatch(r"\+82[- 0-9]{8,17}", contact["telephone"]),
        "Non-publisher contact",
    )
    links = org["sameAs"]
    require(len(links) == 4 and {urlsplit(l).netloc for l in links} == SOCIAL, "Missing publisher links")
    for l in links:
        u = urlsplit(l)
        require(
            u.scheme == "https"
            and not u.fragment
            and u.path.startswith("/")
            and (
                bool(re.fullmatch(r"id=[0-9]+", u.query))
                if u.netloc == "www.facebook.com"
                else not u.query
            ),
            "Unexpected publisher URL",
        )
    return dict(
        logo=logo_path,
        key=digest.hex(),
        links=links,
        legal=org["legalName"],
        email=org["email"],
        phone=contact["telephone"],
        street=address["streetAddress"],
        city=address["addressLocality"],
        region=address["addressRegion"],
        postal=address["postalCode"],
        country=address["addressCountry"],
        latitude=geo["latitude"],
        longitude=geo["longitude"],
    )


def identity():
    sources = [SAVED / f for f in (*ARTICLES, *LISTS, AMP)]
    for kind, n in (("author", 11), ("page", 6)):
        files = list((ARCHIVE / "public").glob(kind + "-*.html"))
        require(len(files) == n, "Missing detail sources")
        sources += files
    values = [normalize(list(nodes(f))) for f in sources]
    require(all(v == values[0] for v in values), "Inconsistent publisher metadata")
    return values[0], len(values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("vultr", "disposable"))
    args = parser.parse_args()
    data, n = identity()
    print(n, "public sources agree on the publisher, four profiles, place and 512px logo")
    if args.target:
        t = Target(args.target)
        count = apply(t, "publisher.sql", [data])
        require(
            json.loads(t.sql("SELECT profile FROM publisher_identity WHERE singleton")) == data,
            "Publisher readback error",
        )
        print(count, "publisher profile inserted. Registered logo confirmed.")


if __name__ == "__main__":
    try:
        main()
    except TransferError as exc:
        raise SystemExit(str(exc))
    except Exception:
        raise SystemExit("Publisher comparison failed. Do not emit profile data.")
