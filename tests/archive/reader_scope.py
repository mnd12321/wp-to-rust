"""Exercise the separate reader role in a disposable DB, on synthetic material only."""

import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "infra/vultr"))
import restore_check as db

ROOT = BASE / "infra/reader"
ROLES = "SET SESSION AUTHORIZATION econ_reader; SET search_path=pg_catalog,reader;"
SEED = """
INSERT INTO media(id,filename,digest,path,thumb,mime,width,height)
 SELECT i,'photo-'||i,repeat(i::text,64),'/photo-'||i,'/thumb-'||i,'image/png',10,10
 FROM generate_series(1,4) i;
INSERT INTO media_objects SELECT digest||'-full',digest,50 FROM media;
INSERT INTO articles(id,live_path,published_at) SELECT i,'/car/article-'||i||'/',
 CASE WHEN i=3 THEN now()+interval '24 hour' ELSE now()-interval '1 hour' END
 FROM generate_series(1,4) i;
INSERT INTO versions(article_id,rev,doc,action)
 SELECT i,r,jsonb_build_object('title',CASE WHEN i=r AND i=1 THEN 'public' ELSE 'held-draft' END,
 'category','car','categories',jsonb_build_array('car'),'author','author','slug','article-'||i,
 'tags',jsonb_build_array(CASE WHEN i=r AND i=1 THEN 'Public-EV' ELSE 'held-tag' END),
 'focus',CASE WHEN i=r AND i=1 THEN 'keyword' ELSE 'held-focus' END,'featured',CASE WHEN r=1 THEN i ELSE 2 END,'blocks','[]'::jsonb),'import'
 FROM generate_series(1,4) i CROSS JOIN generate_series(1,2) r;
INSERT INTO paths SELECT live_path,id,id<>2 FROM articles;
UPDATE articles SET head=2,live=CASE WHEN id IN (1,3) THEN 1 END;
UPDATE articles SET planned=2,due=now()+interval '12 hours' WHERE id=2;
UPDATE articles SET in_trash=true WHERE id=4;
INSERT INTO reader_tags(slug,name) VALUES ('active','Public-EV'),('held','held-tag'),('held-alias','public-ev');
INSERT INTO reader_comments(id,article_id,parent,content,status)
 VALUES(1,1,NULL,'example','approved'),(2,1,NULL,'held-pending','pending'),
 (3,1,2,'held-thread','approved'),(4,3,NULL,'held-future','approved');
"""


VIEWS = frozenset(
    """articles versions published paths reader_redirects
public_index related_picks reader_tags reader_authors reader_freshness channel_config
info_location info_pages publisher_identity wp_imports wp_search_reference
wp_caption_marks wp_figure_blocks wp_videos public_videos feed_rules sitemap_entries
sitemap_byline wp_sitemap_images public_assets media media_variants
wp_image_routes resolved_variants picture_sources video_files wp_static_responses
wp_offloaded wp_recovered media_objects discussion_settings visible_comments
reader_comments attachment_discussions""".split()
)


def check_caption_scope(sql, read):
    # The import archive is never granted to the public reader. Only positions and
    # destinations bound to the live image and caption can leave the projection.
    sql("""INSERT INTO wp_blocks(article_id,token,source,projection)
        SELECT 1,repeat(k,64),'<figure><img><figcaption class="old">'||s||'</figcaption></figure>',
          jsonb_build_object('kind','image','sourceKey',repeat(k,64),'asset',1,
              'variant','/photo.png','caption','첫사진')
        FROM (VALUES ('a',' 첫<br>사진'),('b','첫<strong>사진</strong>'),
               ('c','<a href="https://example.org/@name">첫</a>사진'),
               ('d','<a href="http://example.org/news/view?idxno=23">첫</a>사진'),
               ('e','<span>첫</span>사진'),('f','다른<br>문구'),
               ('1','<a href="/private">첫</a>사진'),
               ('2','<a href="https://example.org/info?ticket=secret">첫</a>사진'),
               ('3','첫<br><strong>사진</strong>'),
               ('4','<a href="https://@example.org/news">첫</a>사진')) input(k,s);
        INSERT INTO versions(article_id,rev,doc,action)
         SELECT 1,3,jsonb_set(doc,'{blocks}',(SELECT jsonb_agg(projection ORDER BY token DESC)
           FROM wp_blocks WHERE article_id=1)),'save' FROM versions WHERE article_id=1 AND rev=1;""")
    assert sql("SELECT count(*) FROM public.wp_caption_marks") == "4"
    assert read("SELECT count(*) FROM wp_caption_marks") == "0"
    sql("UPDATE articles SET head=3,live=3 WHERE id=1")
    assert (
        read(
            "SELECT string_agg(mark||':'||start_at||':'||span_len,',' ORDER BY token) FROM wp_caption_marks"
        )
        == "br:1:0,strong:1:2,a:0:1,a:0:1"
    )
    assert read("SELECT count(*) FROM wp_caption_marks WHERE href IS NOT NULL") == "2"
    for n, (key, val) in enumerate(
        (
            ("caption", "바뀐 문구"),
            ("variant", "/other.jpg"),
            ("sourceKey", "7" * 64),
            ("asset", 2),
            ("credit", "편집부"),
        ),
        4,
    ):
        sql(f"""INSERT INTO versions(article_id,rev,doc,action)
          SELECT 1,{n},jsonb_set(doc,'{{blocks}}',(SELECT jsonb_agg(projection||jsonb_build_object('{key}','{val}'))
            FROM wp_blocks WHERE article_id=1)),'save'
          FROM versions WHERE article_id=1 AND rev=1;
          UPDATE articles SET live={n},head={n} WHERE id=1;""")
        assert read("SELECT count(*) FROM wp_caption_marks") == "0"
    sql("UPDATE articles SET live=3 WHERE id=1")
    assert read("SELECT count(*) FROM wp_caption_marks") == "4"
    sql("UPDATE articles SET live=NULL WHERE id=1")
    assert read("SELECT count(*) FROM wp_caption_marks") == "0"
    sql("UPDATE articles SET live=1 WHERE id=1")
    print("Original caption spans, source swap, correction, withdrawal and link boundaries OK")


def check_ad_search(sql):
    # Only imported, standalone ad tokens are inert. Nothing removes quoted
    # examples, ordinary editorial paragraphs, or the original source fields.
    value = sql(r"""SELECT (public.reader_entry(1,1,now(),jsonb_build_object(
      'title','example','category','car','categories','[]'::jsonb,'tags','[]'::jsonb,
      'blocks',jsonb_build_array(
       jsonb_build_object('kind','paragraph','sourceKey',repeat('a',64),'html','[with_ad type="1"]'),
       jsonb_build_object('kind','paragraph','sourceKey',repeat('b',64),'html',chr(10)||'[with_ad type="2"]'||chr(9)),
       jsonb_build_object('kind','paragraph','html','[with_ad type="1"]'),
       jsonb_build_object('kind','paragraph','sourceKey',repeat('c',64),'html','quote [with_ad type="2"] in text'),
       jsonb_build_object('kind','paragraph','sourceKey',repeat('d',64),'html','[with_ad type="3"]')
     )))).searchable""")
    assert (
        " ".join(value.split())
        == 'example [with_ad type="1"] quote [with_ad type="2"] in text [with_ad type="3"]'
    )


def check_related(sql, read):
    """Break ties by ID, verify before LIMIT, and never draw from a hidden edition."""
    assert read("SELECT count(*) FROM related_picks") == "0"
    sql("""INSERT INTO articles(id,live_path,published_at)
        SELECT i,'/car/example-'||i||'/',
            now()+CASE WHEN i=12 THEN interval '1 day' ELSE interval '-2 hours' END
        FROM generate_series(5,14) i;
        INSERT INTO versions(article_id,rev,doc,action)
        SELECT i,r,jsonb_build_object('title','Example','author','author','slug','example-'||i,
            'category',CASE WHEN i IN (6,7,8) THEN 'car' ELSE 'economy' END,
            'tags',jsonb_build_array(CASE WHEN i IN (5,6,12,13,14) AND r=1 THEN 'PUBLIC-ev' ELSE 'other' END),
            'blocks','[]'::jsonb),'import'
        FROM generate_series(5,14) i CROSS JOIN generate_series(1,2) r;
        INSERT INTO paths SELECT live_path,id,true FROM articles WHERE id>=5;
        UPDATE articles SET head=2, live=CASE WHEN id=13 THEN 2 ELSE 1 END WHERE id>=5;
        UPDATE reader_index SET published_at=now()-interval '1 minute' WHERE id=12;
        UPDATE reader_index SET live=1,tags=ARRAY['public-ev'] WHERE id=13;
        UPDATE reader_index SET published_at=now()+interval '1 hour' WHERE id=14;""")
    order = """SELECT array_agg(b.id ORDER BY b.score,p.published_at DESC,b.id DESC)
       FROM related_picks b JOIN articles p ON p.id=b.id WHERE b.article_id=1"""
    assert read(order) == "{6,5,8,7,11}"
    assert (
        read("""SELECT count(*) FROM related_picks
       WHERE article_id=id OR article_id IN (2,3,4,12) OR id IN (2,3,4,12,13,14)""")
        == "0"
    )
    assert (
        read("""SELECT count(*) FROM (
       SELECT article_id FROM related_picks GROUP BY article_id
       HAVING count(*)>5 OR count(*)<>count(DISTINCT id)) duplicates""")
        == "0"
    )
    sql("UPDATE articles SET live=NULL WHERE id=6")
    assert read(order) == "{5,8,7,11,10}"
    assert read("SELECT count(*) FROM related_picks WHERE article_id=6 OR id=6") == "0"
    sql("UPDATE articles SET live=2 WHERE id=5")
    assert read(order) == "{8,7,11,10,9}"
    print("Current article, tags, sections, ties, withdrawal, future and stale recommendations OK")


def check(env):
    def sql(text, expect=True):
        p = subprocess.run(
            ["site/ops/psql.sh", "-qAt"],
            input=text.encode(),
            cwd=BASE,
            capture_output=True,
            env=env,
            timeout=50,
        )
        if expect and p.returncode:
            raise ValueError(p.stderr.decode().strip()[:300])
        if not expect:
            non_writable = (
                text == ROLES + "DELETE FROM reader_comments"
                and b'cannot delete from view "reader_comments"' in p.stderr
            )
            assert p.returncode and (b"permission denied" in p.stderr or non_writable), (
                text,
                p.stderr[:180],
            )
        return p.stdout.decode().strip()

    def read(text):
        return sql(ROLES + text)

    sql(SEED)
    assert read("SELECT current_user") == "econ_reader"
    policy = (BASE / "site/src/bin/reader_access.sql").read_text()
    # SET SESSION AUTHORIZATION does not load per-login settings. Simulate them
    # locally here. The TLS test uses actual peer login and no SET overrides.
    login = ROLES + "SET default_transaction_read_only=on;"
    assert sql(login + policy) == "t"
    for drift in (
        "GRANT SELECT(author) ON public.reader_comments TO econ_reader;",
        "GRANT INSERT(id) ON public.articles TO econ_reader;",
        "GRANT USAGE ON SEQUENCE public.content_id TO econ_reader;",
        "GRANT EXECUTE ON FUNCTION public.sitemap_assets(jsonb) TO econ_reader;",
        "GRANT TEMP ON DATABASE econdev TO econ_reader;",
        "GRANT newsroom TO econ_reader;",
        "CREATE VIEW reader.unreviewed AS SELECT 1;GRANT SELECT ON reader.unreviewed TO econ_reader;",
        "GRANT CREATE ON SCHEMA reader TO econ_reader;",
        "ALTER VIEW reader.articles RESET (security_barrier);",
        "ALTER VIEW reader.related_picks RESET (security_barrier);",
        "ALTER VIEW reader.wp_caption_marks RESET (security_barrier);",
        "GRANT SELECT(source) ON public.wp_blocks TO econ_reader;",
        "ALTER ROLE econ_projection LOGIN;",
        "ALTER FUNCTION reader.reader_search(text) SECURITY INVOKER;",
        "ALTER FUNCTION reader.reader_search(text) RESET search_path;",
        "ALTER FUNCTION reader.reader_search(text) OWNER TO postgres;",
        "GRANT EXECUTE ON FUNCTION reader.reader_search(text) TO PUBLIC;",
        "GRANT EXECUTE ON FUNCTION reader.reader_search(text) TO econ_reader WITH GRANT OPTION;",
        "ALTER FUNCTION reader.sitemap_news(timestamptz) SECURITY DEFINER;",
        """CREATE OR REPLACE FUNCTION reader.reader_search(input text) RETURNS TABLE(id bigint)
        LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path=pg_catalog,pg_temp
        AS $$ SELECT 1::bigint WHERE false $$;""",
        "GRANT REFERENCES ON public.staff_keys TO econ_reader;",
        "GRANT TRIGGER ON public.articles TO econ_reader;",
        "CREATE SCHEMA stray;GRANT USAGE ON SCHEMA stray TO econ_reader;",
    ):
        assert sql("BEGIN;" + drift + login + policy + "ROLLBACK;") == "f", drift
    assert sql(ROLES + "SET default_transaction_read_only=off;" + policy) == "f"
    assert sql(login + "SET search_path=reader,pg_catalog;" + policy) == "f"
    assert (
        read(
            "SELECT has_schema_privilege(current_user,'public','usage'),has_schema_privilege(current_user,'reader','create'),has_database_privilege(current_user,current_database(),'temp')"
        )
        == "f|f|f"
    )
    assert read("SELECT count(*) FROM pg_auth_members WHERE member=(current_user::regrole)") == "0"
    assert (
        read("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname IN ('public','reader') AND c.relkind IN ('r','p','v','m','f') AND
          (has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE') OR
           has_any_column_privilege(c.oid,'UPDATE,INSERT') OR n.nspname='public' AND has_any_column_privilege(c.oid,'SELECT'))""")
        == "0"
    )
    for statement in (
        "SELECT * FROM public.versions",
        "SELECT * FROM public.staff_accounts",
        "SELECT * FROM public.inquiries",
        "SELECT * FROM public.staff_keys",
        "UPDATE articles SET live=NULL",
        "DELETE FROM reader_comments",
        "DELETE FROM public.reader_comments",
        "DELETE FROM channel_config",
        "SET ROLE newsroom",
    ):
        sql(ROLES + statement, False)
    names = read(
        "SELECT table_name FROM information_schema.views WHERE table_schema='reader' ORDER BY table_name"
    ).splitlines()
    assert set(names) == VIEWS
    allowed = read("""SELECT n.nspname||'.'||p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname IN ('public','reader') AND has_function_privilege(p.oid,'EXECUTE')
      ORDER BY 1""")
    assert allowed.splitlines() == [
        "reader.reader_search",
        "reader.sitemap_assets",
        "reader.sitemap_news",
    ]
    assert (
        read("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname IN ('reader','public') AND CASE WHEN c.relkind='S'
     THEN has_sequence_privilege(c.oid,'SELECT,UPDATE,USAGE') ELSE false END""")
        == "0"
    )
    assert (
        read("""SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname='reader' AND p.prosecdef AND
      (p.proowner<>'econ_projection'::regrole OR NOT coalesce(p.proconfig @> ARRAY['search_path=pg_catalog, pg_temp'],false))""")
        == "0"
    )
    leaked = read(
        " UNION ALL ".join(
            f"SELECT '{name}' WHERE EXISTS (SELECT FROM reader.{name} r WHERE to_jsonb(r)::text LIKE '%held-%')"
            for name in sorted(VIEWS)
        )
    )
    assert not leaked, leaked
    inventory = """SELECT (SELECT count(*) FROM published),(SELECT count(*) FROM versions),
      (SELECT count(*) FROM public_index),(SELECT count(*) FROM sitemap_news(statement_timestamp())),
      (SELECT count(*) FROM reader_tags),(SELECT count(*) FROM media),
      (SELECT count(*) FROM media_objects),(SELECT count(*) FROM visible_comments),(SELECT count(*) FROM reader_comments)"""
    assert read(inventory) == "1|1|1|1|1|1|1|1|1", read(inventory)
    assert read("SELECT slug,name FROM reader_tags") == "active|Public-EV"
    assert read("SELECT doc->>'title',doc->>'focus' FROM published") == "public|keyword"

    # The public lookup returns stable IDs only. Simulate a stale index with
    # an old timestamp or revision without changing the public article itself.
    def matches(term):
        return read(f"SELECT id FROM reader_search({term}) ORDER BY id")

    for term in ("'p'", "'Ub'", "'pUbLiC'", "'public-ev'"):
        assert matches(term) == "1"
    for term in ("''", "NULL", "'he'", "'held-'", "'%'", "'__'", "'p_b'", "'pu%'", "repeat('x',101)"):
        assert not matches(term)
    sql(r"UPDATE reader_index SET searchable='ab%cd ef_gh ij\kl m!no' WHERE id=1")
    for term in ("'ab%'", "'ef_'", r"'ij\k'", "'m!n'"):
        assert matches(term) == "1"
    sql("UPDATE reader_index SET published_at=now()-interval '1 day' WHERE id=3")
    assert not matches("'he'") and not matches("'held-'")
    sql("UPDATE reader_index SET live=2, searchable='stale' WHERE id=1")
    assert not matches("'st'") and not matches("'stale'")
    sql("UPDATE articles SET live=NULL WHERE id=1")
    assert not matches("'pub'")
    assert read(inventory) == "0|0|0|0|0|0|0|0|0", read(inventory)
    sql("UPDATE articles SET live=1 WHERE id=1")
    assert read(inventory) == "1|1|1|1|1|1|1|1|1"
    assert matches("'pub'") == "1"

    # Only registered legacy paths may reveal the underlying object's
    # integrity metadata. An unrelated object is deliberately left unbound.
    sql("""INSERT INTO media_objects(object_key,sha256,byte_count)
       SELECT repeat(k,64)||'-wp',repeat(k,64),23 FROM (VALUES('a'),('b')) keys(k);
       INSERT INTO wp_image_routes(path_hash,path,object_key,mime,action)
       VALUES(repeat('e',64),'/wp-content/uploads/2024/02/public.png',repeat('a',64)||'-wp','image/png','keep')""")
    assert read("SELECT left(sha256,1),byte_count FROM wp_image_routes") == "a|23"
    assert read("SELECT count(*) FROM media_objects WHERE object_key=repeat('b',64)||'-wp'") == "0"
    check_ad_search(sql)
    check_caption_scope(sql, read)
    check_related(sql, read)
    print(
        "Reader-only views",
        len(names),
        "no draft, pending, future, staff or inbox access. Withdrawal and return OK",
    )


def main():
    if not __debug__:
        sys.exit("Do not disable test assertions")
    with db.empty_database() as env:
        migrations = sorted((BASE / "site/migrations").glob("[0-9]*.sql"))
        db.run(["site/ops/psql.sh", "-qAt"], env, b"\n".join(p.read_bytes() for p in migrations))
        role = ROOT / "schema.sql"
        if role.exists():
            cmd = subprocess.run(
                ["site/ops/psql.sh", "-qAt"],
                input=role.read_bytes(),
                cwd=BASE,
                capture_output=True,
                env=env,
                timeout=60,
            )
            if cmd.returncode:
                raise ValueError(cmd.stderr.decode().strip()[-400:])
        check(env)


if __name__ == "__main__":
    main()
