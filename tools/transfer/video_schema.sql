BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required';
 END IF;
END $$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE refs ON COMMIT DROP AS
 SELECT (p->>'id')::bigint article_id,p->>'token' token,p->>'path' path,p->>'source' source,
        (p->>'article')::integer article_ref,(p->>'clip')::integer video_ref,
        CASE WHEN jsonb_typeof(p->'hasKeywords')='boolean' THEN (p->>'hasKeywords')::boolean END original_keywords
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb p FROM raw) x;
ALTER TABLE refs ADD PRIMARY KEY (article_id);
DO $$BEGIN
 IF NOT EXISTS(SELECT FROM refs) OR EXISTS (
    SELECT FROM refs r LEFT JOIN wp_videos v USING(article_id,token)
     LEFT JOIN wp_blocks b USING(article_id,token)
     LEFT JOIN versions x ON x.article_id=r.article_id AND x.rev=1
    WHERE v.token IS NULL OR x.action IS DISTINCT FROM 'import' OR r.original_keywords IS NULL
       OR r.article_ref IS NULL OR r.video_ref IS NULL OR r.path IS NULL OR r.source IS NULL
       OR r.path IS DISTINCT FROM '/'||(x.doc->>'category')||'/'||(x.doc->>'slug')||'/'
       OR r.source IS DISTINCT FROM encode(sha256(convert_to(b.source,'UTF8')),'hex')
       OR NOT (x.doc->'blocks' @> jsonb_build_array(jsonb_build_object('kind','legacy','sourceKey',r.token)))
       OR (v.article_ref IS NOT NULL AND
           (r.article_ref,r.video_ref,r.original_keywords) IS DISTINCT FROM (v.article_ref,v.video_ref,v.original_keywords))
 ) THEN RAISE EXCEPTION 'Conflicting video schema evidence'; END IF;
END$$;
WITH changed AS (
 UPDATE wp_videos v SET article_ref=r.article_ref,video_ref=r.video_ref,original_keywords=r.original_keywords
 FROM refs r WHERE (v.article_id,v.token)=(r.article_id,r.token) AND v.article_ref IS NULL RETURNING 1
) SELECT count(*) FROM changed;
COMMIT;
