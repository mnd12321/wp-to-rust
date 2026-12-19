"""Rehearse the offline projection in an empty local test database. No media delivery or dispatch."""

import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from sitemaps import ARCHIVE, snapshot
from directory import build
from target import Target
from ingest import apply

INITIAL = """
BEGIN;
SET LOCAL statement_timeout='5min';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>''
 OR EXISTS (SELECT FROM articles) OR EXISTS(SELECT FROM wp_imports)
 OR EXISTS (SELECT FROM media) OR EXISTS(SELECT FROM events)
 THEN RAISE EXCEPTION 'empty disposable database required'; END IF;
END $$;
CREATE TEMP TABLE trial(id bigint PRIMARY KEY,j jsonb NOT NULL,images jsonb NOT NULL) ON COMMIT DROP;
COPY trial FROM STDIN WITH (FORMAT csv);
"""
FINAL = r"""\.
INSERT INTO articles(id,created_at,changed_at,published_at,live_path)
 SELECT id,(j->>'published')::timestamptz,(j->>'modified')::timestamptz,
 (j->>'published')::timestamptz,j->>'path' FROM trial;
INSERT INTO versions(article_id,rev,doc,action,saved_at)
 SELECT id,1,j->'doc','import',(j->>'modified')::timestamptz FROM trial;
INSERT INTO paths(path,article_id,active) SELECT j->>'path',id,true FROM trial;
INSERT INTO wp_imports(article_id,guid,source_digest) SELECT id,j->>'guid',j->>'hash' FROM trial;
INSERT INTO wp_blocks(article_id,token,source,projection)
 SELECT id,b->>'sourceKey',src,b FROM trial,
 LATERAL jsonb_array_elements(j->'doc'->'blocks') WITH ORDINALITY AS blocks(b,ord)
 JOIN LATERAL jsonb_array_elements_text(j->'source') WITH ORDINALITY AS original(src,pos) ON pos=ord;
-- This table is ONLY an offline rendering fixture. No media routes or fake image files are installed.
INSERT INTO wp_sitemap_images(article_id,signature,images)
 SELECT id,sitemap_assets(j->'doc'),ARRAY(SELECT jsonb_array_elements_text(images)) FROM trial;
UPDATE articles SET head=1,live=1;
DO $$BEGIN
 IF (SELECT count(*) FROM reader_index)<>10388 OR (SELECT count(*) FROM wp_blocks)<>239706
 OR EXISTS (SELECT FROM events) OR EXISTS (SELECT FROM requests) THEN
  RAISE EXCEPTION 'archive did not reconcile'; END IF;
END$$;
COMMIT;
ANALYZE articles, desk_heads(id,version,category,author), versions(article_id,rev,saved_at), paths, reader_index(id,live,published_at,section,categories,byline,tags);
"""


def populate():
    if not __debug__ or os.environ.get("ECON_LOOP_PORT") != "4281":
        raise SystemExit("Explicit isolated project required")
    target = Target("disposable")
    endpoint = subprocess.check_output(["site/ops/compose.sh", "port", "gateway", "4280"], cwd=BASE)
    assert endpoint.strip() == b"127.0.0.1:4281"
    data = {r["id"]: r for r in snapshot()}
    start = monotonic()
    print("Starting offline import", len(data), "articles", flush=True)
    # Errors can include a line of raw COPY data. Never forward the PostgreSQL output.
    with subprocess.Popen(
        ["site/ops/psql.sh", "-qAt"],
        cwd=BASE,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        text=True,
    ) as p:
        try:
            p.stdin.write(INITIAL)
            send = csv.writer(p.stdin, quoting=csv.QUOTE_ALL, lineterminator="\n")
            with gzip.open(ARCHIVE / "posts.jsonl.gz", "rt", encoding="utf8") as records:
                for raw in records:
                    article = json.loads(raw)
                    ident = article["id"]
                    row = data.pop(ident)
                    assert row["digest"] == article["hash"] and row["path"] == article["path"]
                    send.writerow([ident, raw.strip(), json.dumps(row["images"])])
            assert not data
            p.stdin.write(FINAL)
            p.stdin.close()
        except BrokenPipeError:
            pass
        if p.wait(400) != 0:
            details = p.stderr.read().splitlines()
            error = next(
                (line for line in details if line.startswith("ERROR:")), "Database rejected replay"
            )
            raise SystemExit(error.split(":", 1)[-1][:70])
    print(
        f"Public projection and search index committed locally in {monotonic() - start:.1f}s", flush=True
    )
    directory, stats = build(False)
    # Deliberately missing bylines remain missing in this test. The production importer rejects them.
    assert stats["unconfirmed"] == 5 and stats["authors"] == 6
    assert apply(target, "directory.sql", directory) == len(directory)
    assert apply(target, "directory.sql", directory) == 0
    checks = target.sql("""
      SELECT count(*),count(DISTINCT path),count(DISTINCT id) FROM published;
      SELECT count(*) FROM wp_imports;
      SELECT count(*) FROM reader_index;
      SELECT count(*) FROM wp_blocks;
      SELECT count(*) FROM reader_tags;
      SELECT count(*) FROM events;
      SELECT count(*) FROM wp_image_routes;
      SELECT pg_database_size(current_database());
    """).splitlines()
    assert checks[:7] == ["10388|10388|10388", "10388", "10388", "239706", "26075", "0", "0"]
    print(
        "Article, revision, URL, preserved block and directory counts OK. DB bytes",
        int(checks[7]),
        flush=True,
    )


if __name__ == "__main__":
    populate()
