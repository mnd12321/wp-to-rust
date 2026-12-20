"""Exercise the Google tags from a release fixture only inside a networkless throwaway browser."""

import argparse
import json
import re
import subprocess
import sys

from verify_tag_sources import BASE, Target, extract, render, require, script

IMAGE = "mcr.microsoft.com/playwright:v1.66.0-noble"


def tags(html, article):
    pieces = []
    for tag in re.findall(r"<script\b[^>]*>.*?</script>", html, re.S | re.I):
        if any(
            k in tag
            for k in (
                "www.googletagmanager.com/gtag/js?id=",
                "www.googletagmanager.com/gtm.js?id=",
                "window.dataLayer",
                "gtag('event','view_post'",
            )
        ):
            pieces.append(tag)
    rendered = "\n".join(pieces)
    require(
        rendered.count("gtm.start") == 1 and rendered.count("gtag('event','view_post'") == int(article)
    )
    require(len(rendered) < 8192)
    return rendered


def interactions(source, html):
    """Classify the seven published event rules. Do not store identifiers or article text."""
    match = re.search(r'"resource"\s*:\s*(?=\{)', source)
    require(match)
    cfg, _ = json.JSONDecoder().raw_decode(source[match.end() :])
    names = [item["vtp_eventName"] for item in cfg["tags"] if item["function"] == "__gaawe"]
    require(len(set(names)) == len(names) == 7)

    def pick(*terms):
        (found,) = (n for n in names if all(t in n.lower() for t in terms))
        return found

    ordered = [
        pick("scroll"),
        pick("rel", "view"),
        pick("rel", "click"),
        pick("mobile", "view"),
        pick("mobile", "click"),
        pick("share"),
    ]
    (comments,) = set(names) - set(ordered)
    ordered.append(comments)
    require(all(isinstance(n, str) and len(n) <= 40 for n in ordered))
    require(
        all(
            id_ in html
            for id_ in [
                'id="comments"',
                'id="ssb-share-btn"',
                'data-related="true"',
                'class="bottom-rel-content-wrap"',
            ]
        )
    )
    print(
        "Event names outside GA naming recommendations",
        sum(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", n) for n in ordered),
    )
    return {
        "events": ordered,
        "js": (BASE / "site/src/reader.js").read_text(),
        "css": (BASE / "site/src/news.css").read_text(),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--read-public-tags", required=True, action="store_true")
    p.add_argument("--target", choices=["vultr", "disposable"], required=True)
    p.add_argument("--compare", action="store_true")
    p.add_argument("--interactions", action="store_true")
    p.add_argument("--full-page", action="store_true")
    p.add_argument(
        "--conditions",
        action="store_true",
        help="Also simulate loader failures, consent and page restoration",
    )
    p.add_argument(
        "--additional-returns",
        type=int,
        default=0,
        help="Repeat only the simulated return per page, 0 to 32",
    )
    args = p.parse_args()
    require(0 <= args.additional_returns <= 32 and (args.conditions or not args.additional_returns))
    require(not args.conditions or args.full_page)
    require(not args.full_page or (args.interactions and not args.compare))
    config = extract()
    proof = render(Target(args.target))
    ga = config["analytics"]
    gtm = config["container"]
    require(re.fullmatch(r"G-[A-Z0-9]{8,16}", ga) and re.fullmatch(r"GTM-[A-Z0-9]{4,16}", gtm))
    payload = {
        "home": tags(proof["home"], False),
        "article": tags(proof["article"], True),
        "ga": ga,
        "gtm": gtm,
        "compare": args.compare,
        "conditions": args.conditions,
        "additionalReturns": args.additional_returns,
    }
    require(all(gtm in payload[name] and ga in payload[name] for name in ("home", "article")))
    require(payload["article"].count("'send_to':'" + ga + "',") == 1)
    # Fixed published bootstraps only. No page visit, cookies, vendor events,
    # response persistence, third-party identifiers in arguments or mount of project data.
    vendor = "www.googletagmanager.com"
    payload["bootstrap"] = script(vendor, "/gtm.js?id=" + gtm)
    payload["analytics"] = script(vendor, "/gtag/js?id=" + ga)
    if args.interactions:
        payload["interaction"] = interactions(payload["bootstrap"], proof["article"])
    if args.full_page:
        from reader_http_check import render as origin
        from search import Head

        article = proof["article"]
        path = proof["path"]
        require(re.fullmatch(r"/[a-z]+/[a-zA-Z0-9._~%-]+/", path))
        head = Head(article)
        require(head.tags["canonical"] == "https://econmingle.com" + path and len(article) < 3000000)
        # Use the projected reader's JavaScript, including the threaded replies.
        (reader,) = origin(Target(args.target), [{"path": "/static/reader.js"}])
        require(
            reader["status"] == 200
            and reader["text"]
            == (BASE / "site/src/reader.js").read_text()
            + "\n"
            + (BASE / "site/src/replies.js").read_text()
        )
        payload["interaction"]["js"] = reader["text"]
        payload["full"] = dict(
            article=article,
            home=proof["home"],
            path=path,
            author=head.tags["twitter:data1"],
            **{k: config[k] for k in ("client", "slot", "publisher", "push")},
        )
    core = (BASE / "tests/browser/node_modules/playwright-core").resolve(strict=True)
    check = (BASE / "tests/browser/analytics.mjs").resolve(strict=True)
    counts = (BASE / "tests/browser/tag_counts.mjs").resolve(strict=True)
    require(counts.parent == BASE / "tests/browser" and counts.name == "tag_counts.mjs")
    require(
        core.parent == BASE / "tests/browser/node_modules" and check.parent == BASE / "tests/browser"
    )
    run = subprocess.run(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "-i",
            "--network",
            "none",
            "--read-only",
            "--user",
            "pwuser",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "175",
            "--memory",
            "1200m",
            "--shm-size",
            "256m",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=256m",
            "-e",
            "HOME=/tmp",
            "--entrypoint",
            "node",
            "-w",
            "/checks",
            "-v",
            str(core) + ":/checks/node_modules/playwright-core:ro",
            "-v",
            str(check) + ":/checks/analytics.mjs:ro",
            "-v",
            str(counts) + ":/checks/tag_counts.mjs:ro",
            IMAGE,
            "analytics.mjs",
        ],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=230 + args.additional_returns * 10 if args.conditions else 135,
        check=False,
    )
    for row in run.stdout.decode().splitlines():
        if re.fullmatch(
            r"(home|article) (no-gtm|no-google|denied|granted|pending|slow|restored) (candidate|single) [0-9 ]{13,80}",
            row,
        ):
            print(row)
            continue
        if re.fullmatch(r"(mobile|wide) (normal|ga-first|manager-first|late-reader) [0-9 ]{11,72}", row):
            print(row)
            continue
        if re.fullmatch(
            r"(home|article) (normal|ga-first|manager-first) (candidate|legacy|single) [0-9 ]{11,72}",
            row,
        ):
            print(row)
    if args.interactions:
        print(
            "Interaction columns: scroll, desktop impression and click, mobile impression and click, share, comments impression, page view, article event, script errors."
        )
    require(run.returncode == 0)
    if args.full_page:
        require(
            len(run.stdout.decode().splitlines())
            == (30 + args.additional_returns * 2 if args.conditions else 14)
        )
        if args.conditions:
            print(
                "Last two condition columns: GA cookie present, additional page view only after simulated return."
            )
        print(
            "Actual reader DOM, article author, GA destinations, AdSense and Taboola request URLs, slot and queue order OK"
        )
    print(
        "Networkless replay OK. Columns: direct loaders, container loaders, other Google scripts, page views, article events, other events, script errors."
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        tb = e.__traceback__
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        sys.exit(f"Tag replay incomplete at step {tb.tb_lineno}. All event data suppressed.")
