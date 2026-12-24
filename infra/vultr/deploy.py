"""Package explicitly named inputs and stage a verified build on econ-rust only."""

import argparse
import hashlib
import io
import os
import re
import shlex
import subprocess
import tarfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
INPUTS = {
    "site": "Cargo.toml Cargo.lock",
    "site/src": "main.rs db.rs domain.rs captions.rs files.rs media.rs store.rs download.rs transfer.rs lib.rs pages.rs render.rs syndication.rs editor.html news.css amp.html edition.rs reader.js search.rs sitemap.rs channels.rs info.rs sitemap.css sitemap.xsl contact.js video.rs discussion.rs inquiries.rs intake.rs intake_access.sql distribution.rs delivery.rs delivery_packet.rs operations.rs redirects.rs reader_cache.rs reader_http.rs abilities.rs stock_chart.rs publisher.rs automation.rs automation_review.rs draft_blocks.rs replies.js session.rs staff.rs review.rs figures.rs",
    "site/src/abilities": "read.rs write.rs catalog.rs stocks.rs",
    "site/migrations": "001_editor.sql 002_views.sql 003_media.sql 004_archive.sql 005_integrity.sql 006_legacy_images.sql 007_reader.sql 008_sitemap.sql 009_desk.sql 010_news.sql 011_channels.sql 012_profile.sql 013_info.sql 014_video.sql 015_import.sql 016_discussion.sql 017_staff.sql 018_artifacts.sql 019_review.sql 020_figures.sql 021_inquiries.sql 022_automation.sql 023_publisher.sql 024_distribution.sql 025_delivery.sql 026_operations.sql 027_abilities.sql 028_related_stocks.sql 029_reader_fence.sql 030_redirects.sql 031_sitemap_order.sql 032_responsive.sql 033_feed_cache.sql 034_search.sql 035_delivery_packets.sql 036_search_reference.sql 037_video_schema.sql 038_append_receipts.sql 039_captions.sql",
    "site/ops": "build.sh cargo.sh compose.sh compose.yaml pg_hba.conf pg_ident.conf migrate.sh psql.sh restart.sh",
    "site/tests": "domain.rs media.rs search.rs schema.sql visitor.rs",
    "tests/dev": "check.sh http_check.py media_http.py legacy_check.py vault_check.py reader_check.py sitemap_check.py gallery_check.py news_check.py channel_check.py info_check.py reader_http_check.py visitor.sh video_check.py import_check.py discussion_check.py staff_check.py abilities_check.py review_check.py figures_check.py inquiries_check.py automation_check.py publisher_check.py distribution_check.py delivery_check.py operations_check.py redirects_check.py pictures_check.py settle_check.py reference_check.py freshness_check.py",
    "tools/transfer": "target.py approval.py catalog.py ingest.py pictures.py pictures.sql assets.sql routes.sql sitemaps.sql channels.sql info.sql videos.sql articles.sql aliases.sql comments.sql attachment_comment.sql artifacts.sql review.sql figures.sql terms.sql publisher.sql search_reference.sql video_schema.sql",
}
ASSETS = ["site/dist/assets/desk.css", "site/dist/assets/desk.js"]


def package(full):
    files = [folder + "/" + file for folder, files in INPUTS.items() for file in files.split()]
    if full:
        files.extend(ASSETS)
    data = io.BytesIO()
    with tarfile.open(mode="w", fileobj=data, format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(files):
            f = BASE / name
            if not f.is_file() or f.resolve() != f or not 0 < f.stat().st_size < 12_000_000:
                raise SystemExit("Invalid or missing release file: " + name)
            buf = f.read_bytes()
            if name == "tests/dev/check.sh":
                needed = set(re.findall(r"\btests/dev/[a-z0-9_]+\.(?:py|sh)\b", buf.decode()))
                if needed.difference(files):
                    raise SystemExit(
                        "Missing disposable test in manifest: "
                        + ", ".join(sorted(needed.difference(files)))
                    )
            info = tarfile.TarInfo(name)
            info.size = len(buf)
            info.mode = 0o755 if name.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(buf))
    return data.getvalue()


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    for name in ("check-server", "deploy", "manifest"):
        modes.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    blob = package(not args.check_server)
    release = hashlib.sha256(blob).hexdigest()
    print("Release", release[:14], len(blob), "bytes", flush=True)
    if args.manifest:
        with tarfile.open(fileobj=io.BytesIO(blob)) as t:
            print(*t.getnames(), sep="\n")
        return
    script = (BASE / "infra/vultr/activate.sh").read_text()
    args = ["sudo", "-n", "bash", "-c", script, "econ-rust", release, "full" if args.deploy else "check"]
    subprocess.run(
        [str(BASE / "infra/vultr/ssh.sh"), "econ-rust", shlex.join(args)],
        cwd=BASE,
        input=blob,
        check=True,
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Development host returned status {exc.returncode}")
