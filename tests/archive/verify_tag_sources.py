"""Compare only the public bootstrap scripts. No code execution, events, credentials or copies."""

import argparse
import json
import re
import sys
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tools/transfer"), str(BASE / "tests/dev")]
from channel_check import render
from channels import ARTICLES, SAVED, Page, extract, require
from target import Target


def script(host, path):
    # Caller supplies a fixed hostname and a public container ID validated by extract().
    with closing(HTTPSConnection(host, timeout=15)) as client:
        client.request(
            "GET",
            path,
            headers={
                "Accept": "application/javascript",
                "User-Agent": "Econmingle-ReadOnly-Comparison/1.0",
            },
        )
        response = client.getresponse()
        require(
            response.status == 200
            and response.getheader("Content-Type", "").split(";")[0].lower()
            in ("text/javascript", "application/javascript")
        )
        require(response.getheader("Service-Worker-Allowed", "/") == "/")
        data = response.read(2_000_001)
        require(0 < len(data) <= 2_000_000)
        return data.decode("utf-8")


def destination(value, macros):
    if isinstance(value, list) and len(value) == 2 and value[0] == "macro":
        idx = value[1]
        require(type(idx) is int and 0 <= idx < len(macros))
        macro = macros[idx]
        require(macro.get("function") == "__c")
        return macro.get("vtp_value")
    return value


def inspect_container(source, ga):
    # Parse only the published JSON data inside the bootstrap. Never eval a script.
    (entry,) = re.finditer(r'"resource"\s*:\s*(?=\{)', source)
    cfg, _ = json.JSONDecoder().raw_decode(source[entry.end() :])
    tags = cfg["tags"]
    [(index, tag)] = [(i, t) for i, t in enumerate(tags) if t.get("function") == "__googtag"]
    require(tag.get("vtp_tagId") == ga)
    require("send_page_view" not in json.dumps(tag))
    [rule] = [r for r in cfg["rules"] if any(c[0] == "add" and index in c[1:] for c in r)]
    require(len(rule) == 2 and rule[0][0] == "if" and len(rule[0]) == 2)
    trigger = cfg["predicates"][rule[0][1]]
    require(trigger["function"] == "_eq" and "gtm.init" in trigger.values())
    events = [t for t in tags if t.get("function") == "__gaawe"]
    require(
        len(events) == 7
        and all(destination(t.get("vtp_measurementIdOverride"), cfg["macros"]) == ga for t in events)
    )
    require(all(t.get("vtp_eventName") not in ("page_view", "view_post") for t in events))
    targets = {t["vtp_elementSelector"] for t in tags if t.get("function") == "__evl"}
    require(targets == {"#comments", ".rel-mobile", ".rel-content-wrap"})
    predicates = cfg["predicates"]
    for selector in (".rel-mobile a", ".rel-content-wrap a"):
        require(any(p["function"] == "_css" and selector in p.values() for p in predicates))
    require(any(p["function"] == "_eq" and "ssb-share-btn" in p.values() for p in predicates))
    print(
        len(tags),
        "published tags,",
        len(events),
        "GA events and one Google tag at initialization with the same GA ID",
    )
    print("Two initialization paths. Runtime duplication and receipt unknown.")


def baseline():
    for name in ARTICLES:
        page = Page(SAVED / name)
        nodes = [d for many in page.tags.values() for d in many]
        for ident in ("ssb-share-btn", "comments"):
            require(sum(d.get("id") == ident for d in nodes) == 1)
        classes = [d.get("class", "").split() for d in nodes]
        require(sum("rel-mobile" in c for c in classes) == 1)
        require(not any("rel-content-wrap" in c for c in classes))
        require(any("bottom-rel-content-wrap" in c for c in classes))
        require(not page.lookup("link", "rel", "manifest"))
        require(
            re.search(
                r"@media screen and \(max-width: 767px\)\s*\{[^@]*?\.rel-mobile\s*\{\s*display:\s*block",
                page.source,
            )
        )
    print(
        len(ARTICLES),
        "archived articles with share, comment and mobile hooks. No exact desktop hook or manifest.",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--read-public-scripts", action="store_true")
    p.add_argument("target", choices=("disposable", "vultr"), nargs="?")
    args = p.parse_args()
    config = extract()
    baseline()
    if not args.read_public_scripts:
        return
    inspect_container(
        script("www.googletagmanager.com", "/gtm.js?id=" + config["container"]), config["analytics"]
    )
    worker = script("econmingle.com", "/sw.js")
    require(worker == 'importScripts("https://cdn.taboola.com/webpush/tsw.js");')
    legacy = script("econmingle.com", "/firebase-messaging-sw.js")
    require("firebase" in legacy.lower() and "importScripts" in legacy)
    print(
        "Taboola root worker found. Separate historical Firebase worker requires a lifecycle decision."
    )
    if args.target:
        proof = render(Target(args.target))
        require(proof["pushWorker"]["path"] == "/sw.js" and proof["pushWorker"]["body"] == worker)
        require("firebase-messaging-sw" not in str(proof))
        print("Root worker byte match. No worker installation or vendor execution.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # A server-supplied diagnostic could contain identifiers. Keep it out of stdout.
        sys.exit(
            "Tag comparison incomplete at line "
            + str(exc.__traceback__.tb_next.tb_lineno)
            + ". Recheck the saved baseline and publisher settings."
        )
