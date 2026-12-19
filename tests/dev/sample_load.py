"""A one-time rehearsal for the ten allowlisted public posts. Never updates existing posts."""

import argparse, hashlib, io, json, os, shlex, subprocess, tarfile
from sample_spec import BASE, OUT, IDS

INSTALL = r"""
set -euo pipefail
test "$(id -u)" = 65534
cd /media
tmp=$(mktemp -d .incoming.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
tar -xf - --no-same-owner -C "$tmp"
for file in "$tmp"/*;do
 name="${file##*/}"
 [[ $name =~ ^[a-f0-9]{64}-(full|thumb)$ ]]
 if [[ -e $name ]];then cmp -s -- "$name" "$file" || exit 89;else ln "$file" "$name";fi
done
"""
GUARD = "set -euo pipefail; [[ $(hostname -s) == econ-rust && ! -e /var/www/econmingle.com ]]; cd /opt/econ-rust; grep -qx econ-rust-private-v1 .dev-identity; cd current; "


def run(args, data=b""):
    if target == "vultr":
        cmd = GUARD + "exec " + shlex.join(args)
        args = ["infra/vultr/ssh.sh", "econ-rust", shlex.join(["sudo", "-n", "bash", "-c", cmd])]
        if os.environ.get("ECON_TEST_RUN"):
            raise ValueError("test env and remote are mutually exclusive")
    elif not os.environ.get("ECON_TEST_RUN", "").isdigit():
        raise ValueError("test project ID required")
    r = subprocess.run(args, cwd=BASE, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        # Never include SQL detail, user content or host information in an error report.
        msg = r.stderr.decode(errors="replace")
        safe = [
            s[:170]
            for s in msg.splitlines()
            if "ERROR:" in s
            or "permission denied" in s.lower()
            or "command not found" in s
            or "Cannot" in s
        ]
        raise ValueError((r.returncode, safe[:2]))
    return r.stdout.decode().strip()


def sql(data):
    return run(["site/ops/psql.sh", "-qAt"], data)


def prepare(payload):
    archive = io.BytesIO()
    if not payload["articles"] or {p["id"] for p in payload["articles"]} != IDS:
        raise ValueError("incorrect scope")
    if len(payload["media"]) != 42:
        raise ValueError("unexpected number")
    with tarfile.open(mode="w", fileobj=archive, format=tarfile.USTAR_FORMAT) as tar:
        for photo in payload["media"]:
            digest = photo["digest"]
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("key")
            for suffix in ["full"] if photo.get("variant") else ["full", "thumb"]:
                name = digest + "-" + suffix
                path = OUT / "payload" / name
                if path.is_symlink() or path.resolve() != path:
                    raise ValueError("unexpected link")
                raw = path.read_bytes()
                if suffix == "full" and hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError("source changed")
                if suffix == "thumb" and raw[8:12] != b"WEBP":
                    raise ValueError("bad thumbnail")
                payload.setdefault("objects", []).append(
                    dict(key=name, sha=hashlib.sha256(raw).hexdigest(), size=len(raw))
                )
                entry = tarfile.TarInfo(name)
                entry.uid = entry.gid = 65534
                entry.mode = 0o600
                entry.size = len(raw)
                tar.addfile(entry, io.BytesIO(raw))
    return archive.getvalue()


def main():
    buf = (OUT / "normalized.json").read_bytes()
    data = json.loads(buf)
    archive = prepare(data)
    buf = json.dumps(data, ensure_ascii=False).encode()
    if (
        sql(
            b"SELECT current_database()='econdev' AND current_setting('listen_addresses')='' AND to_regclass('public.media_objects') IS NOT NULL;"
        )
        != "t"
    ):
        raise ValueError("destination not ready")
    run(["site/ops/compose.sh", "exec", "-T", "site", "bash", "-ec", INSTALL], archive)
    ddl = (BASE / "tests/dev/sample.sql").read_bytes()
    inserted = sql(ddl.replace(b"__HEX_JSON__", buf.hex().encode()))
    print("Articles added:", inserted)
    again = sql(ddl.replace(b"__HEX_JSON__", buf.hex().encode()))
    if again != "0":
        raise ValueError("second pass changed articles")
    print("Second run added 0 posts. Revisions retained.")
    check = sql(b"""
    SELECT count(*), sum(n),bool_and(actual=source_digest) FROM (
     SELECT v.article_id,count(*) n,w.source_digest,encode(sha256(convert_to(string_agg(src.source,'' ORDER BY b.i),'UTF8')),'hex') actual
     FROM versions v JOIN wp_imports w USING(article_id) CROSS JOIN LATERAL jsonb_array_elements(v.doc->'blocks') WITH ORDINALITY b(item,i)
     JOIN wp_blocks src ON src.article_id=v.article_id AND src.token=b.item->>'sourceKey' AND src.projection=b.item
     WHERE v.rev=1 GROUP BY v.article_id,w.source_digest
    ) t;
    """)
    if check != "10|163|t":
        raise ValueError("source projection check failed: " + check)
    print("Original bytes and normalized projections match for all 163 blocks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["disposable", "vultr"])
    target = parser.parse_args().target
    main()
