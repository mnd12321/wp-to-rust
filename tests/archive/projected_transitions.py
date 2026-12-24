"""Read across a publication boundary using synthetic documents in a throwaway DB."""

import hashlib
import json
import os
import re
import select
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tests" / d) for d in ("archive", "dev")]
from candidate_trial import requests
from channel_check import sample
from http_check import png
from intake_scope import db, fixture
from reader_http_check import media_requests, validate_media

UPLOAD = "/wp-content/uploads/2026/12/"
SEARCH = "/?s=RaceMarker"
ARTICLE = "/car/synthetic/"
LEGACY = UPLOAD + "legacy.png"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def paths(number):
    stem = UPLOAD + f"photo{number}"
    return [stem + suffix for suffix in (".png", "-thumb.webp", "-small.png")]


def install(sql, media):
    stmts = [
        "UPDATE articles SET live=NULL WHERE id=1",
        "INSERT INTO channel_config(profile) VALUES ('" + json.dumps(sample()) + "'::jsonb)",
    ]

    def store(data, role, parent=None):
        digest = sha(data)
        key = (parent or digest) + "-" + role
        folder = media
        if role == "wp":
            folder = media / "wp" / digest[:2]
            folder.mkdir(parents=True)
            folder.parent.chmod(0o755)
            folder.chmod(0o755)
        target = folder / key
        target.write_bytes(data)
        target.chmod(0o444)
        stmts.append(f"INSERT INTO media_objects VALUES ('{key}','{digest}',{len(data)})")
        return digest

    for i in (101, 102):
        original, thumb, small = paths(i)
        digest = store(png(i), "full")
        # Lossless 2x1 WebP versions of the two synthetic PNGs.
        pixel = "53" if i == 101 else "63"
        store(
            bytes.fromhex(
                "5249464620000000574542505650384c130000002f010000000f300c"
                + pixel
                + "760aa8f90f1e6444ff0300"
            ),
            "thumb",
            digest,
        )
        variant = store(png(i + 10), "full")
        stmts.append(f"""INSERT INTO media(id,filename,digest,path,thumb,mime,width,height,alt)
         VALUES({i},'photo{i}.png','{digest}','{original}','{thumb}','image/png',2,1,'caption{i}');
         INSERT INTO media_variants VALUES ('{small}',{i},'{variant}','image/png',2,1)""")
    digest = store(png(155), "wp")
    token = sha(LEGACY.removeprefix("/wp-content/uploads/").encode())
    stmts.append(
        f"INSERT INTO wp_image_routes VALUES ('{token}','{LEGACY}','{digest}-wp','image/png','keep')"
    )

    for article, slug in [(100, "synthetic"), (200, "sharing")]:
        stmts.append(f"""INSERT INTO articles(id,live_path,published_at)
         VALUES({article},'/car/{slug}/',now()-interval '1 minute');
         INSERT INTO paths VALUES('/car/{slug}/',{article},true)""")
        for rev, word in enumerate(("first", "second"), 1):
            name = "RaceMarker" if article == 100 else "Shared"
            doc = dict(
                title=f"{name} {word}-edition",
                slug=slug,
                category="car",
                categories=["car"],
                author="author",
                tags=[],
                featured=100 + rev,
                blocks=[dict(kind="paragraph", html=f"Paragraph {word}")],
            )
            stmts.append(f"""INSERT INTO versions(article_id,rev,doc,action)
             VALUES({article},{rev},'{json.dumps(doc)}','import')""")
        stmts.append(f"UPDATE articles SET head=2 WHERE id={article}")
    stmts.append("UPDATE articles SET live=1 WHERE id=100")
    sql(";\n".join(stmts) + ";")


def overlap(env, fetch, path, update):
    """Pause after selecting stories, before reading the corresponding photos."""
    with (
        ThreadPoolExecutor(1) as worker,
        subprocess.Popen(
            ["site/ops/psql.sh", "-qAt"],
            cwd=BASE,
            env=env,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as p,
    ):

        def one(statement):
            p.stdin.write(statement + ";\n")
            p.stdin.flush()
            if not select.select([p.stdout], [], [], 8)[0]:
                raise TimeoutError("No response from local fixture")
            result = p.stdout.readline().strip()
            assert result, "Lost disposable DB connection"
            return result

        assert (
            one("""BEGIN; SET LOCAL idle_in_transaction_session_timeout='16s';
          LOCK TABLE public.wp_image_owners IN ACCESS EXCLUSIVE MODE; SELECT 1""")
            == "1"
        )
        try:
            response = worker.submit(fetch, [dict(path=path)])
            until = time.monotonic() + 6
            while (
                one("""SELECT count(*) FROM pg_locks l
              WHERE l.relation='public.wp_image_owners'::regclass AND NOT l.granted
                AND l.mode='AccessShareLock' AND l.pid<>pg_backend_pid()""")
                == "0"
            ):
                if response.done():
                    response.result()
                    raise AssertionError("Projector skipped the image query")
                if time.monotonic() >= until:
                    raise TimeoutError("No waiting reader")
                time.sleep(0.015)
            assert one(update + "; COMMIT; SELECT 1") == "1"
        finally:
            p.stdin.close()
            p.wait(timeout=8)
        return response.result(timeout=16)[0]


def check_edition(row, allowed):
    html = row["text"]
    flags = tuple(
        marker in html for marker in ("first-edition", "photo101", "second-edition", "photo102")
    )
    editions = {1: (True, True, False, False), 2: (False, False, True, True), None: (False,) * 4}
    assert row["status"] in (200, 404) and flags in [editions[i] for i in allowed], (
        "Inconsistent title and picture on a single response",
        row["status"],
        flags,
        allowed,
    )
    if flags != editions[None]:
        assert row["status"] == 200
    for i in (101, 102):
        if not flags[0 if i == 101 else 2]:
            assert f"caption{i}" not in html


def check_media(fetch, visible, validators):
    inputs = []
    for path in [*paths(101), *paths(102), LEGACY]:
        inputs += media_requests(path, validators.get(path, "*"))
    rows = fetch(inputs)
    for offset in range(0, len(rows), 5):
        path = inputs[offset]["path"]
        group = rows[offset : offset + 5]
        live = path == LEGACY or any(path in paths(i) for i in visible)
        tag = validate_media(group, live, archived=path == LEGACY)
        if live:
            assert validators.setdefault(path, tag) == tag
        else:
            assert all(
                not r["headers"].get("last-modified")
                and not r["text"].startswith("RIFF")
                and r["sha256"] not in {t.strip('"') for t in validators.values()}
                for r in group
            )


def symlink_trial(media, fetch):
    original = media / (sha(png(101)) + "-full")
    saved = media.parent / "original"
    original.rename(saved)
    try:
        original.symlink_to(sha(png(102)) + "-full")
        for r in fetch([dict(path=paths(101)[0], first_bytes=partial) for partial in (False, True)]):
            assert r["status"] == 503 and "etag" not in r["headers"]
            assert r["headers"]["cloudflare-cdn-cache-control"] == "no-store"
            assert r["sha256"] not in (sha(png(102)), sha(png(102)[:4]))
    finally:
        if original.is_symlink():
            original.unlink()
        saved.rename(original)


def search_counts(sql, fetch):
    # Newer hidden stories must not displace a visible item, fill the
    # final page or create a next page, even if a future index date drifts.
    sql("""INSERT INTO articles(id,live_path,published_at)
             SELECT i,'/car/result-'||i||'/',CASE WHEN i>320 THEN now()+interval '1 day'
             ELSE now()-interval '1 minute' END FROM generate_series(301,345) i;
           INSERT INTO versions(article_id,rev,doc,action)
             SELECT id,1,jsonb_build_object('title','SortMarker IndexItem'||id,'slug','result-'||id,
              'category','car','categories',jsonb_build_array('car'),'author','author','blocks','[]'::jsonb),
              'import' FROM articles WHERE id BETWEEN 301 AND 345;
           INSERT INTO paths SELECT live_path,id,true FROM articles WHERE id BETWEEN 301 AND 345;
           UPDATE articles SET head=1,live=CASE WHEN id<=311 OR id>320 THEN 1 END
              WHERE id BETWEEN 301 AND 345;
           UPDATE reader_index SET published_at=now()-interval '1 second' WHERE id>320""")
    for amp in ("", "&amp=1"):
        rows = fetch([dict(path=base + "?s=SortMarker" + amp) for base in ("/", "/page/2/", "/page/3/")])
        for row, want in zip(rows, [list(range(311, 301, -1)), [301], []], strict=True):
            assert row["status"] == (200 if want else 404)
            ids = list(dict.fromkeys(int(i) for i in re.findall(r"IndexItem(\d+)", row["text"])))
            assert ids == want, (ids, want)
            assert "/page/3/?" not in row["text"]
    print("Public search order and final page exclude drafts and stale future rows", flush=True)


def archived_form_and_news(sql, fetch):
    # A quoted example in real prose is not a standalone plugin instruction.
    marker = "[rank_math_contact_info]"
    example = f"예시 문구에 {marker}를 넣습니다."
    consent = "동의문 원문 유지 <동의> & 안내"
    page = dict(
        title="연락 안내",
        image=None,
        consent=consent,
        meta={"description": example},
        events=[
            ["open", "p"],
            ["text", example],
            ["close", "p"],
            ["contact", ""],
            ["text", "\n" + marker + "\n"],
            ["open", "p"],
            ["close", "p"],
        ],
    )
    sql(f"""UPDATE info_pages SET contents='{json.dumps(page)}'::jsonb WHERE path='/contact/'""")
    for amp, row in enumerate(fetch([{"path": "/contact/"}, {"path": "/contact/?amp=1"}])):
        assert row["status"] == 200
        html = row["text"]
        body = html.split('<div class="policy">', 1)[1].split("</article>", 1)[0]
        assert html.count(marker) == html.count(example) >= 3
        assert f'<meta name="description" content="{example}">' in html
        assert body.count(example) == body.count(marker) == 1 and "<p></p>" not in body
        if amp:
            assert "문의 양식 열기" in body and "<form" not in body
        else:
            assert body.count('id="contact-form"') == 1
            assert (
                '<div class="terms" id="consent-text">동의문 원문 유지 &lt;동의&gt; &amp; 안내</div>'
                in body
            )
    print(
        "Contact prose, meta, schema and consent preserved, standalone token removed in HTML and AMP",
        flush=True,
    )

    for zone in ("UTC", "Asia/Seoul"):
        for reader in ("newsroom", "econ_reader"):
            view = "reader" if reader == "econ_reader" else "public"
            records = sql(f"""BEGIN;
            SET LOCAL TIME ZONE '{zone}';
            UPDATE articles SET published_at=now()-interval '50 hours',live=2 WHERE id=100;
            UPDATE articles SET published_at=now()-interval '47 hours 59 minutes',live=1 WHERE id=200;
            SET LOCAL ROLE {reader};
            SELECT id,updated>now()-interval '1 hour' FROM {view}.sitemap_entries WHERE id IN (100,200) ORDER BY id;
            SELECT 'included',id FROM {view}.sitemap_news(now()) WHERE id IN (100,200);
            SELECT 'expired',count(*) FROM {view}.sitemap_news(now()+interval '1 minute') WHERE id IN (100,200);
            ROLLBACK;""")
            assert records.splitlines() == ["100|t", "200|t", "included|200", "expired|0"], (
                zone,
                reader,
                records,
            )
    print(
        "Fresh edits cannot reset 48 hours, exact news boundary for both roles, UTC and Seoul OK",
        flush=True,
    )


def caption_history(sql, fetch):
    from xml.etree.ElementTree import fromstring

    # Recreate the archive layout without editor-supplied HTML. Captions in the
    # editor stay plain text. Only the old source and live bindings can add marks.
    link = "https://example.org/@source"
    labels = ["기준🚙사진", "사진 출처", "기관제공", "새 설명"]
    snippets = [
        "기준🚙<br>사진",
        "사진 <strong>출처</strong>",
        f'<a href="{link}">기관</a>제공',
        "<span>새 설명</span>",
    ]
    blocks = []
    for number, (caption, raw) in enumerate(zip(labels, snippets, strict=True)):
        key = sha(f"caption-{number}".encode())
        block = dict(
            kind="image", sourceKey=key, asset=101, variant=paths(101)[2], alt="자료", caption=caption
        )
        sql(f"""INSERT INTO wp_blocks VALUES(100,'{key}','<figure><figcaption class="old">{raw}</figcaption></figure>',
             '{json.dumps(block)}')""")
        blocks.append(block)
    for rev, values in [(3, blocks), (4, [dict(b, caption="직접 수정") for b in blocks])]:
        sql(f"""INSERT INTO versions(article_id,rev,doc,action)
             SELECT 100,{rev},jsonb_set(doc,'{{blocks}}',doc->'blocks'||'{json.dumps(values)}'::jsonb),'save'
              FROM versions WHERE article_id=100 AND rev=1""")

    def outputs(revision):
        sql(f"UPDATE articles SET head=4,live={revision} WHERE id=100")
        responses = fetch([dict(path=p) for p in (ARTICLE, ARTICLE + "?amp=1", "/feed/", "/feed/atom/")])
        assert len(responses) == 4 and all(r["status"] == 200 for r in responses)
        for r in responses[:2]:
            yield r["text"]
        for r, tag in zip(responses[2:], ["encoded", "content"], strict=True):
            entries = [node.text or "" for node in fromstring(r["text"]).findall(".//{*}" + tag)]
            matches = [text for text in entries if "Paragraph first" in text]
            assert len(matches) == 1
            yield matches[0]

    cases = snippets.copy()
    cases[2] = f'<a href="{link}" rel="noopener noreferrer">기관</a>제공'
    cases[3] = labels[3]
    for article in outputs(3):
        assert re.findall(r"<figcaption>(.*?)</figcaption>", article, re.S) == cases
    for article in outputs(4):
        assert (
            link not in article
            and re.findall(r"<figcaption>(.*?)</figcaption>", article, re.S) == ["직접 수정"] * 4
        )
    for article in outputs(3):
        assert re.findall(r"<figcaption>(.*?)</figcaption>", article, re.S) == cases
    sql("UPDATE articles SET live=1 WHERE id=100")
    print(
        "Live caption spans, explicit corrections and history restore in HTML, AMP, RSS and Atom OK",
        flush=True,
    )


def check(env, sql, media, fetch):
    validators = {}
    check_edition(fetch([dict(path=SEARCH)])[0], [1])
    check_media(fetch, {101}, validators)
    symlink_trial(media, fetch)
    print("Published and draft media visibility OK", flush=True)
    row = overlap(env, fetch, SEARCH, "UPDATE articles SET live=2 WHERE id=100")
    check_edition(row, [1, 2])
    check_edition(fetch([dict(path=SEARCH)])[0], [2])
    check_media(fetch, {102}, validators)
    print("Replacement during search OK", flush=True)
    row = overlap(env, fetch, SEARCH, "UPDATE articles SET live=NULL WHERE id=100")
    check_edition(row, [2, None])
    check_edition(fetch([dict(path=SEARCH)])[0], [None])
    check_media(fetch, set(), validators)
    print("Withdrawal during search OK", flush=True)
    for path in (
        SEARCH + "&amp=1",
        "/search/RaceMarker/feed/rss2/",
        "/search/RaceMarker/feed/atom/",
        ARTICLE,
    ):
        # The final case also exercises a cacheable URL with caching turned off.
        if path == ARTICLE:
            sql("UPDATE reader_freshness SET enabled=false")
        sql("UPDATE articles SET live=1 WHERE id=100")
        row = overlap(env, fetch, path, "UPDATE articles SET live=2 WHERE id=100")
        check_edition(row, [1, 2])
        current = fetch([dict(path=path)])[0]
        check_edition(current, [2])
        sql("UPDATE articles SET live=NULL WHERE id=100")
        retired = fetch([dict(path=path)])[0]
        check_edition(retired, [None])
        assert retired["status"] == 404
    print(
        "AMP, both search feeds and an uncached article agree across replacement and withdrawal",
        flush=True,
    )
    sql("UPDATE reader_freshness SET enabled=true")
    sql("UPDATE articles SET live=1 WHERE id IN (100,200); UPDATE articles SET live=NULL WHERE id=100")
    check_media(fetch, {101}, validators)
    sql("UPDATE articles SET live=NULL,planned=1,due=now()+interval '4 hours' WHERE id=200")
    check_media(fetch, set(), validators)
    print("Only the last withdrawal revokes a shared image, archived URLs remain visible", flush=True)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required")
    os.umask(0o077)
    with fixture() as (env, sql, _), TemporaryDirectory(dir=db.DIR) as temp:
        media, vault = [Path(temp) / name for name in ("media", "vault")]
        for folder in (media, vault):
            folder.mkdir()
            folder.chmod(0o755)
        install(sql, media)
        archived_form_and_news(sql, lambda batch: requests(env, media, vault, batch))
        caption_history(sql, lambda batch: requests(env, media, vault, batch))
        check(env, sql, media, lambda batch: requests(env, media, vault, batch))
        search_counts(sql, lambda batch: requests(env, media, vault, batch))
