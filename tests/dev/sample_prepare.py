"""Normalize an allowlisted set of public articles before loading the isolated DB."""

import html, json, os, subprocess
from pathlib import Path
from urllib.parse import urlsplit
from sample_spec import BASE, OUT, IDS

os.umask(0o077)
meta = json.loads((OUT / "meta.json").read_text())
blocks = json.loads((OUT / "articles.json").read_text())
paths = {
    int(i): p
    for i, p, *_ in [
        line.rstrip().split("\t")
        for line in (BASE / ".local/analysis/published.tsv").read_text().splitlines()
    ]
}
if {p["id"] for p in meta["articles"]} != IDS:
    raise ValueError("article set changed")
full = {r["id"]: r for r in meta["media"] if not r.get("variant")}
variants = {(r["id"], r["path"]) for r in meta["media"] if r.get("variant")}
entries = []
for p in meta["articles"]:
    k = p["id"]
    sections = [t["slug"] for t in p["terms"] if t["type"] == "category"]
    tags = [html.unescape(t["name"]) for t in p["terms"] if t["type"] == "post_tag"]
    path = paths[k]
    category = path.split("/")[1]
    if category not in sections or path != "/" + category + "/" + p["slug"] + "/":
        raise ValueError("URL drift")
    archive = blocks[str(k)]
    items = archive["blocks"]
    originals = []
    for b in items:
        originals.append(b.pop("source"))
        if b["kind"] == "image":
            asset = b["asset"]
            url = urlsplit(b.pop("url")).path
            if url != full[asset]["path"]:
                if (asset, url) not in variants:
                    raise ValueError("variant missing")
                b["variant"] = url
            for field in ["caption", "alt"]:
                b[field] = html.unescape(b[field])
    description = p["seo"] or ""
    if description and all(token=="%excerpt%" for token in description.split()):
        description = ""
    doc = dict(
        title=html.unescape(p["title"]),
        author=p["author"],
        category=category,
        categories=sections,
        tags=tags,
        slug=p["slug"],
        excerpt=p["summary"],
        seoDescription=description,
        featured=p["featured"],
        blocks=items,
    )
    entries.append(
        dict(
            id=k,
            doc=doc,
            path=path,
            guid=p["guid"],
            published=p["published"],
            modified=p["modified"],
            source=originals,
            hash=archive["hash"],
        )
    )
(OUT / "input.json").write_text(
    json.dumps({"articles": entries, "media": meta["media"]}, ensure_ascii=False)
)
subprocess.run(
    [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--pull=never",
        "--memory=1g",
        "-v",
        str(BASE / "site") + ":/src:ro",
        "-v",
        str(BASE / ".local/dev/build") + ":/build",
        "-v",
        str(BASE / ".local/cargo-cache") + ":/cache",
        "-v",
        str(OUT) + ":/fixture",
        "-e",
        "CARGO_HOME=/cache",
        "-e",
        "CARGO_TARGET_DIR=/build",
        "-w",
        "/src",
        "rust:1-slim-bookworm",
        "cargo",
        "run",
        "--example",
        "prepare",
        "--offline",
        "--locked",
        "-j",
        "2",
    ],
    check=True,
)
