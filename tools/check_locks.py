"""Validate lock sources and the Linux server dependency tree without network access.
Run after site/ops/cargo.sh fetch --locked. No configuration or environment files are read.
"""

import base64
import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CRATES = "registry+https://github.com/rust-lang/crates.io-index"


def require(condition, msg):
    if not condition:
        raise SystemExit(msg)


def crates():
    site = ROOT / "site"
    manifest = tomllib.loads((site / "Cargo.toml").read_text())
    require(manifest["lints"]["rust"].get("unsafe_code") == "forbid", "Rust safety lint missing")
    packages = tomllib.loads((site / "Cargo.lock").read_text())["package"]
    cache = ROOT / ".local/cargo-cache/registry/cache"
    local = []
    total = 0
    for record in packages:
        if "source" not in record:
            local.append(record["name"])
            continue
        require(
            record["source"] == CRATES and re.fullmatch("[0-9a-f]{64}", record.get("checksum", "")),
            "Unpinned crate",
        )
        filename = record["name"] + "-" + record["version"] + ".crate"
        require(re.fullmatch(r"[a-zA-Z0-9_.+-]+", filename), "Invalid package name or version")
        choices = list(cache.glob("index.crates.io-*/" + filename))
        require(
            len(choices) == 1 and choices[0].resolve() == choices[0] and choices[0].is_file(),
            "Missing or ambiguous registry archive",
        )
        with choices[0].open("rb") as obj:
            require(
                hashlib.file_digest(obj, "sha256").hexdigest() == record["checksum"],
                "Cargo archive checksum mismatch",
            )
        total += 1
    require(
        local == [manifest["package"]["name"]] and total > 0, "Unexpected workspace or path dependency"
    )
    # Cargo.lock also contains optional dependencies. Check what is actually selected.
    tree = subprocess.check_output(
        [
            str(site / "ops/cargo.sh"),
            "tree",
            "--locked",
            "--offline",
            "--target",
            "x86_64-unknown-linux-gnu",
            "--edges",
            "normal,build",
            "--prefix",
            "none",
            "--format",
            "{p}",
        ],
        cwd=ROOT,
        text=True,
    )
    names = {line.split()[0] for line in tree.splitlines() if line.strip()}
    require("jiff" in names and "chrono" not in names, "Unexpected calendar dependency selected")
    print(total, "crates checked. Linux release dependency selection and unsafe code policy OK")


def npm(folder):
    root = ROOT / folder
    package = json.loads((root / "package.json").read_bytes())
    lock = json.loads((root / "package-lock.json").read_bytes())
    require(
        package.get("private") is True and lock.get("lockfileVersion") == 3, "Unexpected npm package"
    )
    entries = lock["packages"]
    for field in ("name", "version", "dependencies", "devDependencies", "optionalDependencies"):
        require(package.get(field) == entries[""].get(field), "Lock and manifest differ")
    for path, item in entries.items():
        if not path:
            continue
        src = urlsplit(item.get("resolved", ""))
        token = item.get("integrity", "")
        require(
            src.scheme == "https"
            and src.netloc == "registry.npmjs.org"
            and src.path.endswith(".tgz")
            and not src.query
            and not src.fragment
            and token.startswith("sha512-")
            and len(base64.b64decode(token[7:], validate=True)) == 64
            and not item.get("link"),
            "Unexpected npm source or integrity metadata",
        )
    print(folder, len(entries) - 1, "public registry tarballs with SHA-512 pins")


if __name__ == "__main__":
    crates()
    for directory in ["site/ui", "tools/blocks", "tests/amp", "tests/browser"]:
        npm(directory)
