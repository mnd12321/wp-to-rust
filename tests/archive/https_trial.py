"""Rehearse HTTPS on an anonymous copy of a verified recovery receipt. No ports on the host."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra/vultr"))
import offline_reader as read
import restore_check as db
from restore_check import require, run
from target import TransferError

APP = "https://econmingle.com"
INDEX = "/sitemap_index.xml"
NEWS = "/news-sitemap.xml"
GATEWAY = "caddy:2.10-alpine"
CLIENT = "mcr.microsoft.com/playwright:v1.66.0-noble"
# Official linux/amd64 Node 22 client, with no browser installation on the small VM.
PORTABLE = (
    "docker.io/library/node@sha256:b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975"
)


def sample_assets(sql, items):
    # Only keys from the verified backup can reach the scratch volume. Exercise
    # encoded names as well as plain ASCII and a compressed representation.
    choices = {r[0]: r for r in items if r[0].endswith("-wp")}
    require(choices and len(choices) < 50000, "Expected the archive review recovery set")
    keys = ",".join("'" + k + "'" for k in choices)
    records = sql(f"""WITH candidates AS (
      SELECT r.object_key,r.path,r.mime,position('%' in r.path)>0 encoded,
       row_number() over(partition by r.mime,position('%' in r.path)>0 order by m.byte_count desc,r.path_hash) pos
      FROM wp_image_routes r JOIN media_objects m USING(object_key)
      WHERE r.object_key IN ({keys}) AND r.action='keep'
      AND r.mime IN ('image/jpeg','image/png','image/webp') AND m.byte_count BETWEEN 4096 AND 5000000)
      SELECT json_build_array(object_key,path,mime) FROM candidates
      WHERE pos=1 ORDER BY mime,encoded;""")
    selected = {}
    images = []
    for key, path, mime in map(json.loads, records.splitlines()):
        require(
            path.startswith("/wp-content/uploads/")
            and path.isascii()
            and not set(path) & set("?#\\\r\n"),
            "Unexpected media URL",
        )
        selected[key] = row = choices[key]
        images.append(dict(path=path, mime=mime, digest=row[2], size=row[3]))
    require(len(images) >= 2, "Missing archived photo samples")
    return list(selected.values()), images


@contextmanager
def restored(label):
    start = monotonic()
    dump, digest = db.verified_dump(label)
    summary, rows = db.offline_input(dump, digest)
    with db.empty_database() as original:

        def sql(statement):
            return run(["site/ops/psql.sh", "-qAt"], original, statement.encode()).decode().strip()

        db.restore_database(original, dump, sql)
        tables = set(sql(db.INVENTORY_SQL).splitlines())
        db.validate_exclusions(sql, tables)
        require(db.db_digest(sql, tables) == summary, "Mismatch in recovered database")
        print(
            "Checked sealed recovery database",
            len(tables),
            "tables",
            round(monotonic() - start),
            "s",
            flush=True,
        )
        sql((ROOT / "site/migrations/037_video_schema.sql").read_text())
        sql((ROOT / "site/migrations/039_captions.sql").read_text())
        db.verify_registered(sql, rows, [])
        allowed, images = sample_assets(sql, rows)
        db.verify_files(allowed)
        snap = read.scrubbed(original, sql)
        db.require_isolation(sql)
        count = sql("SELECT count(*) FROM published")
    with db.empty_database() as scratch:
        anon = read.read_only(scratch, snap)
        del snap
        require(count == anon("SELECT count(*) FROM published"), "Missing article paths")
        db.restore_files(scratch, allowed)
        print(
            "Anonymous read-only replica",
            count,
            "articles",
            len(images),
            "files",
            round(monotonic() - start),
            "s",
            flush=True,
        )
        yield scratch, anon, images


def packets(env, sql):
    number, path, author, info = json.loads(
        sql("""SELECT json_build_array(p.id,p.path,r.path,
        (SELECT path FROM info_pages ORDER BY id LIMIT 1))
        FROM published p JOIN public_index i ON (i.id,i.live)=(p.id,p.live)
        JOIN reader_authors r ON r.byline=i.byline
        ORDER BY p.published_at DESC,p.id DESC LIMIT 1""")
    )
    category = "/category/" + path.split("/")[1] + "/"
    paths = [
        "/",
        path,
        path + "?amp=1",
        category,
        category + "?amp=1",
        author,
        info,
        "/robots.txt",
        "/ads.txt",
        "/ads",
        "/sw.js",
        "/static/reader.js",
        "/static/contact.js",
        INDEX,
        "/feed/",
        "/feed/atom/",
        "/feed/csfeed/",
        "/comments/feed/",
        "/comments/feed/atom/",
        path + "feed/",
        "/locations.kml",
        "/main-sitemap.xsl",
        "/video-sitemap.xsl",
        "/news-sitemap.xsl",
        "/main-sitemap.css",
        "/video-sitemap.css",
        "/news-sitemap.css",
        "/feed/mdfeed/",
        "/feed/rss2/",
    ]
    old = [dict(path=p) for p in paths]
    old += [
        dict(path=p)
        for p in [
            "/?p=" + str(number),
            "/feed",
            "/desk",
            "/api/articles",
            "/preview",
            "/health",
            "/wp-admin/",
            "/not-a-real-rehearsal-page/",
        ]
    ]
    old += [dict(path=path + "?amp=1&src=probe", host="www.econmingle.com")]
    initial = read.requests(env, old)
    require(
        [r["status"] for r in initial[len(paths) :]] == [301, 301, 404, 404, 404, 404, 404, 404, 301],
        "Unexpected private, missing or redirected path",
    )
    robots = initial[paths.index("/robots.txt")]["text"]
    require(
        "User-agent: *\nAllow: /\n" in robots
        and {line.split()[1] for line in robots.splitlines() if line.startswith("Sitemap: ")}
        == {APP + INDEX, APP + NEWS},
        "Missing public crawler rules",
    )
    require(initial[-1]["headers"]["location"] == APP + old[-1]["path"], "WWW redirect lost query")

    docs = [node.findtext("{*}loc") for node in ET.fromstring(initial[paths.index(INDEX)]["text"])]
    require(
        len(set(docs)) == len(docs)
        and APP + NEWS in docs
        and all(re.fullmatch(r"https://econmingle\.com/[a-z0-9-]+\.xml", p) for p in docs),
        "Missing sitemap entries",
    )
    extra = [dict(path=p[len(APP) :]) for p in docs]
    rows = initial + read.requests(env, extra)
    safe = [
        "cache-control",
        "cloudflare-cdn-cache-control",
        "x-robots-tag",
        "content-type",
        "content-security-policy",
        "x-frame-options",
        "referrer-policy",
        "location",
        "x-content-type-options",
    ]
    items = []
    for spec, r in zip(old + extra, rows, strict=True):
        h = r["headers"]
        if spec["path"] in paths or spec in extra:
            require(r["status"] == 200, "Public resource missing")
        require(
            "set-cookie" not in h
            and "age" not in h
            and h.get("cloudflare-cdn-cache-control") == "no-store",
            "Unsafe original headers",
        )
        items.append(
            dict(
                **spec,
                status=r["status"],
                size=r["size"],
                digest=r["sha256"],
                etag=h.get("etag"),
                headers={k: h.get(k) for k in safe},
            )
        )
    require(len(extra) > 5, "Missing child set")
    return dict(items=items, children=len(docs))


def mount(path, dest):
    require(
        path == path.resolve() and path.is_file() and path.is_relative_to(ROOT), "Invalid file mount"
    )
    return ["-v", str(path) + ":" + dest + ":ro"]


def volume(name, dest):
    require(
        re.fullmatch("econmingle-check-[0-9]{11}_(dev_media|db_sock)", name),
        "Invalid temporary namespace",
    )
    require(
        run(["docker", "volume", "inspect", "--format", "{{.Name}}", name]).decode().strip() == name,
        "Missing scratch volume",
    )
    return ["--mount", "type=volume,src=" + name + ",dst=" + dest + ",readonly"]


def container(net, user="65534:65534"):
    return [
        "--pull=never",
        "--network",
        net,
        "--user",
        user,
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--pids-limit=98",
        "--memory=730m",
        "--log-driver=none",
    ]


@contextmanager
def isolated(args):
    # Keep the ID only, never use a name supplied by the caller for removal.
    id_ = run(["docker", "run", "--rm", "-d", *args]).decode().strip()
    require(re.fullmatch("[a-f0-9]{64}", id_), "No test ID")
    try:
        yield id_
    finally:
        subprocess.run(
            ["docker", "rm", "-f", id_], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
        )


def root_cert(cid):
    for _ in range(50):
        cert = subprocess.run(
            ["docker", "exec", cid, "cat", "/data/caddy/pki/authorities/local/root.crt"],
            capture_output=True,
            timeout=5,
        )
        if cert.returncode == 0:
            require(
                re.fullmatch(
                    rb"-----BEGIN CERTIFICATE-----[\nA-Za-z0-9+/=]+-----END CERTIFICATE-----\s*",
                    cert.stdout,
                ),
                "Missing ephemeral CA",
            )
            return cert.stdout.decode()
        sleep(0.1)
    raise TransferError("Could not start the temporary HTTPS proxy")


def dedicated_reader(env, sql):
    """Install the candidate only in the second, detached, anonymous replica."""
    ident = env["ECON_TEST_RUN"]
    require(
        re.fullmatch("[0-9]{11}", ident) and env.get("ECON_INTEGRATION_TEST") == "disposable",
        "Invalid role rehearsal",
    )
    project = "econmingle-check-" + ident
    stage = ROOT / "infra/reader"
    require(
        sql(
            "SELECT current_database(),current_setting('listen_addresses')='',(SELECT rolconfig @> ARRAY['default_transaction_read_only=on'] FROM pg_roles WHERE rolname='newsroom'),(SELECT count(*) FROM staff_accounts),(SELECT count(*) FROM inquiries)"
        )
        == "econdev|t|t|0|0",
        "Expected the anonymous, unopened replica",
    )
    tag = run([*db.COMPOSE, "ps", "-q", "db"], env).decode().strip()
    require(
        re.fullmatch("[a-f0-9]{64}", tag)
        and run(
            [
                "docker",
                "inspect",
                "--format",
                '{{index .Config.Labels "com.docker.compose.project"}}',
                tag,
            ]
        )
        .decode()
        .strip()
        == project,
        "Foreign test database",
    )
    # Change only this isolated project's two read-only configuration mounts.
    scoped = dict(
        env,
        ECON_CONFIG_DIR=str(stage),
        ECON_VAULT_DIR=str(ROOT / ".local/dev/test-vault" / ident),
        COMPOSE_DISABLE_ENV_FILE="1",
    )
    run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "--project-name",
            project,
            "-f",
            str(ROOT / "site/ops/compose.yaml"),
            "up",
            "-d",
            "--no-deps",
            "--force-recreate",
            "--wait",
            "db",
        ],
        scoped,
    )
    sql((stage / "schema.sql").read_text())
    # The source of this volume is exclusively the checked historical image sample.
    run(
        [
            *db.COMPOSE,
            "run",
            "-T",
            "--rm",
            "--no-deps",
            "--entrypoint",
            "chown",
            "prepare",
            "-Rh",
            "33:33",
            "/media",
        ],
        env,
    )

    def peer(uid, user, statement, want=True):
        p = subprocess.run(
            [
                *db.COMPOSE,
                "exec",
                "-T",
                "--user",
                uid,
                "db",
                "psql",
                "-X",
                "-qAt",
                "-w",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                user,
                "-d",
                "econdev",
            ],
            input=statement.encode(),
            cwd=ROOT,
            env=env,
            capture_output=True,
            timeout=65,
        )
        if want:
            require(p.returncode == 0, "Peer identity or projection query failed")
        else:
            require(
                p.returncode != 0 and b"Peer authentication failed" in p.stderr,
                "Unexpected role mapping",
            )
        return p.stdout.decode().strip()

    peer("65534:65534", "econ_reader", "SELECT 1", False)
    peer("33:33", "newsroom", "SELECT 1", False)
    require(
        peer(
            "33:33",
            "econ_reader",
            "SELECT current_user,current_setting('transaction_read_only'),has_schema_privilege('public','USAGE'),count(*) FROM published;",
        )
        == "econ_reader|on|f|" + sql("SELECT count(*) FROM published"),
        "Reader inventory or transaction scope mismatch",
    )
    print("Reader peer, role separation, published count and isolated photo mount OK", flush=True)


def trial(env, sql, images, projected=False, *, portable=False):
    ident = env["ECON_TEST_RUN"]
    require(
        re.fullmatch("[0-9]{11}", ident) and env["ECON_INTEGRATION_TEST"] == "disposable",
        "Invalid reader replica",
    )
    payload = packets(env, sql)
    if projected:
        dedicated_reader(env, sql)
    require(not portable or projected, "The VM proof requires the isolated reader")
    folder = ROOT / ".local/dev/build" / ("release" if portable else "debug")
    app = folder / ("public_reader" if projected else "examples/tls_reader")
    project = "econmingle-check-" + ident
    with isolated(
        [
            *container("none", "33:33" if projected else "65534:65534"),
            *mount(app, "/reader"),
            *volume(project + "_db_sock", "/var/run/postgresql"),
            *volume(project + "_dev_media", "/media"),
            "--entrypoint",
            "/reader",
            "postgres:17-bookworm",
            "--isolated-test",
        ]
    ) as upstream:
        network = run(
            [
                "docker",
                "inspect",
                "--format",
                "{{.HostConfig.NetworkMode}} {{len .HostConfig.PortBindings}}",
                upstream,
            ]
        )
        require(network.strip() == b"none 0", "Unexpected upstream networking")
        net = "container:" + upstream
        with isolated(
            [
                *container(net),
                "--cap-add",
                "NET_BIND_SERVICE",
                "--tmpfs",
                "/data:uid=65534,gid=65534,mode=0700,size=8m",
                "--tmpfs",
                "/config:uid=65534,gid=65534,mode=0700,size=4m",
                *mount(ROOT / "tests/archive/Caddyfile.trial", "/etc/caddy/Caddyfile"),
                GATEWAY,
                "caddy",
                "run",
                "--config",
                "/etc/caddy/Caddyfile",
            ]
        ) as proxy:
            payload.update(ca=root_cert(proxy), images=images)
            p = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "-i",
                    *container(net, "node" if portable else "pwuser"),
                    *mount(ROOT / "tests/archive/https_trial.mjs", "/trial.mjs"),
                    "--entrypoint",
                    "node",
                    PORTABLE if portable else CLIENT,
                    "/trial.mjs",
                ],
                input=json.dumps(payload).encode(),
                capture_output=True,
                timeout=190,
            )
            for line in p.stdout.decode().splitlines():
                if re.fullmatch(r"(HTTPS|Failed) [A-Za-z0-9 .-]{1,150}", line):
                    print(line, flush=True)
            require(p.returncode == 0 and p.stdout.count(b"HTTPS ") == 2, "Local HTTPS checks failed")


def story_trial(env, sql, *, portable=False):
    """Stream the full archive through each account. Keep only digests in memory."""
    ident = env["ECON_TEST_RUN"]
    require(
        re.fullmatch("[0-9]{11}", ident) and env.get("ECON_INTEGRATION_TEST") == "disposable",
        "Refusing a persistent project",
    )
    project = "econmingle-check-" + ident
    expected = [
        tuple(map(int, row.split("|")))
        for row in sql("SELECT id,live FROM published ORDER BY id").splitlines()
    ]
    require(expected and len(set(expected)) == len(expected), "Missing live revisions")
    start = monotonic()

    def stream(binary, account, flag):
        args = [
            "docker",
            "run",
            "--rm",
            *container("none", account),
            *mount(binary, "/app/reader"),
            *volume(project + "_db_sock", "/var/run/postgresql"),
            "--entrypoint",
            "/app/reader",
            "postgres:17-bookworm",
            flag,
        ]
        with subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdout=subprocess.PIPE
        ) as child:
            try:
                for i, key in enumerate(expected, 1):
                    line = child.stdout.readline(24 * 1024**2)
                    require(line.endswith(b"\n"), f"Stopped reader at article {i}")
                    p = json.loads(line)
                    require(
                        (p["id"], p["live"]) == key and p["html"] and p["amp"],
                        f"Wrong revision at article {i}",
                    )
                    yield tuple(hashlib.sha256(p[k].encode()).digest() for k in ("html", "amp"))
                    if i % 1000 == 0 or i == len(expected):
                        print(
                            "Read",
                            i,
                            "of",
                            len(expected),
                            "articles as",
                            account,
                            round(monotonic() - start),
                            "s",
                            flush=True,
                        )
                require(
                    child.stdout.read(1) == b"" and child.wait(timeout=24) == 0,
                    "Extra article or incomplete reader",
                )
            finally:
                if child.poll() is None:
                    child.terminate()

    baseline = list(stream(ROOT / "site/dist/bin/server", "65534:65534", "--release-archive"))
    profile = "release" if portable else "debug"
    rendered = stream(
        ROOT / ".local/dev/build" / profile / "public_reader", "33:33", "--isolated-stories"
    )
    try:
        for i, (before, after) in enumerate(zip(baseline, rendered, strict=True), 1):
            require(before[0] == after[0], f"Different HTML at article {i}")
            require(before[1] == after[1], f"Different AMP at article {i}")
    finally:
        rendered.close()
    print(
        "Reader parity OK",
        len(expected),
        "articles and",
        2 * len(expected),
        "HTML/AMP pairs",
        flush=True,
    )


def main():
    if not __debug__ or os.environ.get("ECON_TEST_RUN"):
        sys.exit("Run separately from the application")
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", required=True, help="Local verified dump basename")
    cli.add_argument(
        "--projected", action="store_true", help="Exercise the dedicated reader identity and views"
    )
    cli.add_argument(
        "--stories", action="store_true", help="Compare every live article with the dedicated role"
    )
    args = cli.parse_args()
    with restored(args.offline) as data:
        trial(*data, projected=args.projected or args.stories)
        if args.stories:
            story_trial(data[0], data[1])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, TransferError, subprocess.TimeoutExpired) as err:
        sys.exit(str(err) if isinstance(err, TransferError) else "Local reader rehearsal interrupted")
