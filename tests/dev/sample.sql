\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='4s';
DO $$BEGIN IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN RAISE EXCEPTION 'isolated dev database only';END IF;END$$;
CREATE TEMP TABLE intake(payload text) ON COMMIT DROP;
COPY intake FROM STDIN;
__HEX_JSON__
\.
CREATE TEMP TABLE intake_articles ON COMMIT DROP AS
 SELECT (j->>'id')::bigint AS id,j FROM intake,LATERAL jsonb_array_elements(convert_from(decode(payload,'hex'),'UTF8')::jsonb->'articles') AS j;
CREATE TEMP TABLE intake_media ON COMMIT DROP AS
 SELECT (j->>'id')::bigint AS id,j FROM intake,LATERAL jsonb_array_elements(convert_from(decode(payload,'hex'),'UTF8')::jsonb->'media') AS j;
DO $$BEGIN
 IF (SELECT count(*) FROM intake_articles)<>10 OR (SELECT count(*) FROM intake_media)<>42 THEN RAISE EXCEPTION 'unexpected sample set';END IF;
 IF EXISTS(SELECT FROM intake_articles src INNER JOIN articles a USING(id) LEFT JOIN wp_imports w ON w.article_id=a.id WHERE w.source_digest IS DISTINCT FROM src.j->>'hash') THEN
  RAISE EXCEPTION 'existing article ID does not belong to this sample';END IF;
 IF EXISTS(SELECT FROM intake_media src INNER JOIN media m USING(id) WHERE src.j->>'variant' IS NULL AND (m.digest<>src.j->>'digest' OR m.path<>src.j->>'path')) THEN
  RAISE EXCEPTION 'image ID collision';END IF;
END$$;
CREATE TEMP TABLE object_intake ON COMMIT DROP AS
SELECT j->>'key' AS object_key,j->>'sha' AS sha256,(j->>'size')::bigint AS byte_count
FROM intake,LATERAL jsonb_array_elements(convert_from(decode(payload,'hex'),'UTF8')::jsonb->'objects') AS j;
INSERT INTO media_objects SELECT * FROM object_intake ON CONFLICT DO NOTHING;
DO $$BEGIN IF EXISTS(SELECT * FROM object_intake EXCEPT SELECT * FROM media_objects) THEN RAISE EXCEPTION 'object integrity mismatch';END IF;END$$;
INSERT INTO media(id,filename,digest,path,thumb,mime,width,height,alt,caption,credit,description,created_at)
 SELECT id,regexp_replace(j->>'file','^.*/',''),j->>'digest',j->>'path',j->>'thumb',j->>'mime',(j->>'width')::int,(j->>'height')::int,
 coalesce(j->>'alt',''),coalesce(j->>'caption',''),'',coalesce(j->>'description',''),(j->>'created')::timestamptz
 FROM intake_media WHERE j->>'variant' IS NULL ON CONFLICT(id) DO NOTHING;
INSERT INTO media_variants(media_id,path,digest,mime,width,height)
 SELECT id,j->>'path',j->>'digest',j->>'mime',(j->>'width')::int,(j->>'height')::int
 FROM intake_media WHERE j->>'variant'='true' ON CONFLICT(path) DO NOTHING;
DO $$BEGIN
 IF EXISTS(SELECT FROM intake_media m LEFT JOIN media_variants v ON v.path=m.j->>'path'
 WHERE m.j->>'variant'='true' AND (v.media_id IS DISTINCT FROM m.id OR v.digest IS DISTINCT FROM m.j->>'digest')) THEN RAISE EXCEPTION 'unmatched variant'; END IF;
END$$;
DELETE FROM intake_articles i USING wp_imports w WHERE w.article_id=i.id;
INSERT INTO articles(id,created_at,changed_at,published_at,live_path)
 SELECT id,(j->>'published')::timestamptz,(j->>'modified')::timestamptz,(j->>'published')::timestamptz,j->>'path' FROM intake_articles;
INSERT INTO versions(article_id,rev,doc,action,saved_at)
 SELECT id,1,j->'doc','import',(j->>'modified')::timestamptz FROM intake_articles;
INSERT INTO paths(path,article_id,active) SELECT j->>'path',id,true FROM intake_articles;
INSERT INTO wp_blocks(article_id,token,source,projection)
 SELECT id,b->>'sourceKey',(j->'source')->>((i-1)::int),b FROM intake_articles,
 LATERAL jsonb_array_elements(j->'doc'->'blocks') WITH ORDINALITY AS flat(b,i);
INSERT INTO wp_imports(article_id,guid,source_digest) SELECT id,j->>'guid',j->>'hash' FROM intake_articles;
UPDATE articles a SET head=1,live=1 FROM intake_articles i WHERE i.id=a.id;
SELECT count(*) AS new_articles FROM intake_articles;
COMMIT;
