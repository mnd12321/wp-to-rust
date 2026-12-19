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
        rendered.count("gtm.start") == 1
        and rendered.count("gtag('event','view_post'") == int(article)
    )
    require(len(rendered) < 8192)
    return rendered


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--read-public-tags", required=True, action="store_true")
    p.add_argument("--target", choices=["vultr", "disposable"], required=True)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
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
    }
    require(all(gtm in payload[name] and ga in payload[name] for name in ("home", "article")))
    require(payload["article"].count("'send_to':'" + ga + "',") == 1)
    # Fixed published bootstraps only. No page visit, cookies, vendor events,
    # response persistence, third-party identifiers in arguments or mount of project data.
    vendor = "www.googletagmanager.com"
    payload["bootstrap"] = script(vendor, "/gtm.js?id=" + gtm)
    payload["analytics"] = script(vendor, "/gtag/js?id=" + ga)
    core = (BASE / "tests/browser/node_modules/playwright-core").resolve(strict=True)
    check = (BASE / "tests/browser/analytics.mjs").resolve(strict=True)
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
            IMAGE,
            "analytics.mjs",
        ],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=135,
        check=False,
    )
    for row in run.stdout.decode().splitlines():
        if re.fullmatch(
            r"(home|article) (normal|ga-first|manager-first) (candidate|legacy|single) [0-9 ]{11,72}",
            row,
        ):
            print(row)
    require(run.returncode == 0)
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
