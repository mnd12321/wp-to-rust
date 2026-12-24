"""Exercise the Google tags from a release fixture only inside a networkless throwaway browser."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from verify_tag_sources import BASE, Target, extract, render, require, script

IMAGE = "mcr.microsoft.com/playwright:v1.66.0-noble"


def run_container(args, data, timeout):
    # Killing the CLI on timeout can leave a browser running in the daemon.
    with tempfile.TemporaryDirectory(prefix="reader-analytics-") as scratch:
        cid = Path(scratch) / "container"
        try:
            return subprocess.run(
                ["docker", "run", "--init", "--rm", "--cidfile", str(cid), *args],
                input=data,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if cid.is_file() and not cid.is_symlink():
                value = cid.read_text().strip()
                if re.fullmatch("[a-f0-9]{64}", value):
                    subprocess.run(
                        ["docker", "rm", "-f", value], capture_output=True, timeout=20, check=False
                    )
            raise


def provenance(text, pairs):
    # Only fixed-size counters from the probe are safe to report. Third-party
    # script output, request URLs and even unexpected CDP messages stay private.
    rows = {"home": [], "article": []}
    for line in text.splitlines():
        if re.fullmatch(r"probe (home|article)( [0-9]{1,2}){14}", line):
            _, name, *counts = line.split()
            rows[name].append(tuple(map(int, counts)))
    require(pairs > 0 and len(rows["home"]) == len(rows["article"]) == pairs)
    return tuple(map(sum, zip(*(rows["home"] + rows["article"]), strict=True)))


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
    for path in ("gtm.js", "gtag/js"):
        require(rendered.count("www.googletagmanager.com/" + path + "?id=") == 1)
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


def response_policy(row, html):
    h = row["headers"]
    fields = {
        "cache-control": "public, max-age=0, must-revalidate",
        "cloudflare-cdn-cache-control": "no-store",
        "x-frame-options": "SAMEORIGIN",
        "x-content-type-options": "nosniff",
        "referrer-policy": "strict-origin-when-cross-origin",
        "content-type": "text/html; charset=utf-8",
    }
    require(
        row["status"] == 200
        and row["text"] == html
        and h.get("content-length") == str(len(html.encode()))
    )
    require(
        all(h.get(k) == v for k, v in fields.items())
        and "frame-ancestors 'self'" in h.get("content-security-policy", "")
    )
    fields["content-security-policy"] = h["content-security-policy"]
    require(set(h) <= set(fields) | {"content-length", "x-reader-cache"})
    return fields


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
    p.add_argument(
        "--history-rounds",
        type=int,
        default=0,
        help="Only test actual back/forward cache restores in isolated Chromium, 1 to 24 per page",
    )
    args = p.parse_args()
    require(
        0 <= args.history_rounds <= 24
        and (not args.history_rounds or (args.full_page and not args.conditions))
    )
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
        "historyRounds": args.history_rounds,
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
        reader, home, story = origin(
            Target(args.target), [{"path": "/static/reader.js"}, {"path": "/"}, {"path": path}]
        )
        require(
            reader["status"] == 200
            and reader["text"]
            == (BASE / "site/src/reader.js").read_text()
            + "\n"
            + (BASE / "site/src/replies.js").read_text()
        )
        payload["interaction"]["js"] = reader["text"]
        payload["full"] = dict(
            policies=dict(
                home=response_policy(home, proof["home"]), article=response_policy(story, article)
            ),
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
    probe = (BASE / "tests/browser/tag_probe.mjs").resolve(strict=True)
    require(probe.parent == BASE / "tests/browser" and probe.name == "tag_probe.mjs")
    require(
        core.parent == BASE / "tests/browser/node_modules" and check.parent == BASE / "tests/browser"
    )
    run = run_container(
        [
            "--pull=never",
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
            "-v",
            str(probe) + ":/checks/tag_probe.mjs:ro",
            IMAGE,
            "analytics.mjs",
        ],
        json.dumps(payload).encode(),
        timeout=(
            65 + args.history_rounds * 19
            if args.history_rounds
            else 230 + args.additional_returns * 10
            if args.conditions
            else 135
        ),
    )
    for row in run.stdout.decode().splitlines():
        if re.fullmatch(
            r"(home|article) (no-gtm|no-google|denied|granted|pending|slow|restored|history) (candidate|single) [0-9 ]{13,80}",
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
    if args.history_rounds or args.conditions:
        pairs = args.history_rounds or (1 + args.additional_returns)
        summary = provenance(run.stderr.decode(errors="replace"), pairs)
        print("Manager nodes, starts and loads", *summary[:3])
        print("Manager sources (parser, manager, tag, unknown)", *summary[3:7])
        print("Tag loads by manager and manager requests after return", *summary[7:9])
        print("Return view sources (parser, manager, tag, unknown), unexpected IDs", *summary[9:])
    if args.history_rounds:
        lines = run.stdout.decode().splitlines()
        require(run.returncode == 0 and len(lines) == args.history_rounds * 2)
        for name in ("article", "home"):
            batch = [line.split() for line in lines if line.startswith(name + " history candidate ")]
            require(
                len(batch) == args.history_rounds
                and all(len(row) == 12 and row[-2] == "1" and row[-1] in {"0", "1"} for row in batch)
            )
            print(
                name,
                "history restorations",
                len(batch),
                "with one extra view",
                sum(int(row[-1]) for row in batch),
            )
        print("Trusted browser restores, single document fetch, initial page and article attribution OK")
        return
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
