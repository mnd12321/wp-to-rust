BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE proposed ON COMMIT DROP AS
 SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS j FROM raw;
WITH a AS (
 INSERT INTO reader_authors(path,byline,summary,page_title,description)
 SELECT j->>'path',j->>'byline',j->>'summary',coalesce(j->>'title',''),coalesce(j->>'description','')
 FROM proposed WHERE j->>'kind'='author'
 ON CONFLICT(path) DO UPDATE SET summary=excluded.summary,page_title=excluded.page_title,description=excluded.description
 WHERE reader_authors.byline=excluded.byline AND reader_authors.page_title='' AND excluded.page_title<>''
 AND (reader_authors.summary='' OR reader_authors.summary=excluded.summary)
 AND (reader_authors.description='' OR reader_authors.description=excluded.description)
 RETURNING 1
), t AS (
 INSERT INTO reader_tags(slug,name) SELECT j->>'slug',j->>'name' FROM proposed WHERE j->>'kind'='tag'
 ON CONFLICT DO NOTHING RETURNING 1
) SELECT (SELECT count(*) FROM a)+(SELECT count(*) FROM t);
DO $$ BEGIN
 IF EXISTS(SELECT j->>'path',j->>'byline',j->>'summary',coalesce(j->>'title',''),coalesce(j->>'description','')
           FROM proposed WHERE j->>'kind'='author'
           EXCEPT SELECT path,byline,summary,page_title,description FROM reader_authors)
    OR EXISTS(SELECT j->>'slug',j->>'name' FROM proposed WHERE j->>'kind'='tag'
           EXCEPT SELECT slug,name FROM reader_tags)
 THEN RAISE EXCEPTION 'Existing public directory entry would change'; END IF;
END $$;
COMMIT;
