-- One transaction, preserving all first-pass evidence and editorial history.
BEGIN;
SET LOCAL lock_timeout='6s';
SET LOCAL statement_timeout='90s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE evidence ON COMMIT DROP AS
 WITH payload AS MATERIALIZED (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS j FROM raw)
 SELECT (j->>'article')::bigint AS article_id,j->>'source' AS source_digest,
  j->>'path' AS published_path,j->>'proof' AS proof,j->'defaults' AS defaults,
  (j->>'review')::boolean AS needs_review,(j#>>'{picture,featured}')::bigint AS featured,
  j#>>'{picture,key}' AS picture_hash,j#>>'{picture,path}' AS picture_path,
  (j#>>'{picture,width}')::int AS picture_width,(j#>>'{picture,height}')::int AS picture_height,
  j#>>'{picture,wire}' AS wire
 FROM payload;
ALTER TABLE evidence ADD PRIMARY KEY(article_id);
ANALYZE evidence;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM evidence)
 OR EXISTS(SELECT FROM evidence e LEFT JOIN wp_imports i USING(article_id)
  LEFT JOIN wp_reconciliation r USING(article_id)
  LEFT JOIN versions v ON v.article_id=e.article_id AND v.rev=1
  WHERE r.article_id IS NULL OR v.action IS DISTINCT FROM 'import'
   OR e.source_digest IS DISTINCT FROM i.source_digest
   OR e.published_path IS DISTINCT FROM '/'||(v.doc->>'category')||'/'||(v.doc->>'slug')||'/'
   OR (e.defaults?'seoDescription' AND (r.search_review
      OR coalesce(r.defaults->>'seoDescription',v.doc->>'seoDescription','')<>''
      OR coalesce(v.doc->>'excerpt','')<>''))
   OR (e.featured IS NOT NULL AND e.featured IS DISTINCT FROM (v.doc->>'featured')::bigint))
 THEN RAISE EXCEPTION 'Different or incomplete article metadata'; END IF;
 IF EXISTS(SELECT FROM evidence e LEFT JOIN wp_image_routes p ON p.path_hash=e.picture_hash
   WHERE e.picture_hash IS NOT NULL AND
    (p.action IS DISTINCT FROM 'keep' OR e.wire IS DISTINCT FROM p.path
     OR (e.picture_path<>p.path AND encode(sha256(convert_to(
        normalize(substr(e.picture_path,length('/wp-content/uploads/')+1),NFC),'UTF8')),'hex')<>p.path_hash)
     OR NOT EXISTS(SELECT FROM wp_image_owners o WHERE o.path_hash=p.path_hash
        AND o.kind<>'original' AND (o.width,o.height)=(e.picture_width,e.picture_height))
     OR EXISTS(SELECT FROM wp_offloaded w WHERE w.object_key=p.object_key)))
 THEN RAISE EXCEPTION 'Unverified public sharing asset'; END IF;
END$$;

CREATE TEMP TABLE incoming ON COMMIT DROP AS
 SELECT article_id,proof,defaults,needs_review,featured,picture_hash,picture_path,picture_width,picture_height
 FROM evidence;
CREATE TEMP TABLE additions ON COMMIT DROP AS
 SELECT n.* FROM incoming n WHERE NOT EXISTS
  (SELECT FROM wp_search_reference s WHERE s.article_id=n.article_id);
DO $$ BEGIN
 IF EXISTS(SELECT FROM additions) THEN
   INSERT INTO wp_search_reference SELECT * FROM additions;
 END IF;
 IF EXISTS(SELECT * FROM incoming EXCEPT SELECT s.* FROM wp_search_reference s JOIN incoming i USING(article_id))
 THEN RAISE EXCEPTION 'Conflicting reference, entire batch rolled back'; END IF;
END$$;
SELECT count(*) FROM additions;
COMMIT;
