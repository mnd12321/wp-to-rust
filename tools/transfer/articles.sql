-- This transaction never calls the publish API. History and queued changes are append-only.
BEGIN;
SET LOCAL lock_timeout='8s';
SET LOCAL statement_timeout='90s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE batch ON COMMIT DROP AS
 WITH raw_json AS MATERIALIZED (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS j FROM raw)
 SELECT (j->>'id')::bigint AS id,j->>'guid' AS guid,j->>'hash' AS digest,j->>'path' AS path,
  (j->>'published')::timestamptz AS published,(j->>'modified')::timestamptz AS modified,
  j->'doc' AS doc,j->'initial' AS initial,j->'source' AS originals,
  ARRAY(SELECT jsonb_array_elements_text(j->'images')) AS images,
  ARRAY(SELECT jsonb_array_elements_text(j->'keys')) AS keys,
  (j->>'hold')::boolean AS content_review,(j->>'searchReview')::boolean AS search_review
 FROM raw_json;
ALTER TABLE batch ADD PRIMARY KEY(id);
CREATE UNIQUE INDEX ON batch(path);
ANALYZE batch (id,path);

-- Pin to the verified immutable initial version. A newer head, live version, new
-- alias or scheduled article created while copying is never a reason to update it.
CREATE TEMP TABLE planned ON COMMIT DROP AS
 SELECT b.*,a.id IS NULL AS fresh,
 CASE WHEN a.id IS NOT NULL AND b.initial IS NOT NULL AND v.doc=b.initial THEN b.initial ELSE b.doc END AS version_one
 FROM batch b LEFT JOIN articles a USING(id)
 LEFT JOIN versions v ON (v.article_id,v.rev)=(a.id,1);
ALTER TABLE planned ADD PRIMARY KEY(id);
ANALYZE planned (id,path,fresh);
DO $$BEGIN
 IF NOT (SELECT count(*) BETWEEN 1 AND 500 FROM batch)
 OR EXISTS(SELECT FROM batch b WHERE id NOT BETWEEN 1 AND 199999999 OR published>now()
  OR published IS NULL OR modified IS NULL OR cardinality(images)<>cardinality(keys)
  OR jsonb_array_length(doc->'blocks')<>jsonb_array_length(originals)
  OR digest IS DISTINCT FROM encode(sha256(convert_to(array_to_string(ARRAY(
        SELECT jsonb_array_elements_text(originals)),''),'UTF8')),'hex')
  OR path IS DISTINCT FROM '/'||(doc->>'category')||'/'||(doc->>'slug')||'/')
 OR EXISTS(SELECT FROM planned p JOIN media m USING(id))
 OR EXISTS(SELECT FROM planned p LEFT JOIN wp_imports i ON i.article_id=p.id
  LEFT JOIN versions v ON (v.article_id,v.rev)=(p.id,1)
  LEFT JOIN paths u ON u.path=p.path AND u.article_id=p.id
  WHERE NOT fresh AND (i.source_digest IS DISTINCT FROM p.digest OR i.guid IS DISTINCT FROM p.guid
   OR v.action IS DISTINCT FROM 'import' OR v.doc IS DISTINCT FROM p.version_one
   OR v.saved_at IS DISTINCT FROM p.modified OR u.path IS NULL))
 OR EXISTS(SELECT FROM batch b WHERE NOT EXISTS(SELECT FROM reader_authors a WHERE a.byline=b.doc->>'author'))
 OR EXISTS(SELECT name FROM batch b,LATERAL jsonb_array_elements_text(b.doc->'tags') t(name)
  EXCEPT SELECT name FROM reader_tags)
 THEN RAISE EXCEPTION 'Article identity, path, author, tag or revision mismatch'; END IF;
END$$;

CREATE TEMP TABLE blocks ON COMMIT DROP AS
 SELECT p.id,a.b->>'sourceKey' AS token,p.originals->>((a.n-1)::int) AS source,a.b AS projection,
        a.n-1 AS position
 FROM planned p,LATERAL jsonb_array_elements(p.version_one->'blocks') WITH ORDINALITY AS a(b,n);
CREATE UNIQUE INDEX ON blocks(id,token);
ANALYZE blocks (id,token);
DO $$ BEGIN
 IF EXISTS(SELECT FROM blocks b WHERE b.source IS NULL OR b.token IS DISTINCT FROM
   encode(sha256(convert_to(b.id::text||'/'||b.position::text||'/'||b.source,'UTF8')),'hex'))
 OR EXISTS(SELECT FROM planned p WHERE NOT fresh AND
   (SELECT count(*) FROM wp_blocks w WHERE w.article_id=p.id)<>jsonb_array_length(p.originals))
 OR EXISTS(SELECT FROM blocks b JOIN planned p USING(id) LEFT JOIN wp_blocks w
   ON (w.article_id,w.token)=(b.id,b.token) WHERE NOT fresh AND
   (b.source IS DISTINCT FROM w.source OR b.projection IS DISTINCT FROM w.projection))
 OR EXISTS(SELECT FROM planned p,LATERAL unnest(sitemap_assets(p.doc)) a(id)
   LEFT JOIN media m ON m.id=a.id WHERE m.id IS NULL)
 OR EXISTS(SELECT FROM planned p,LATERAL jsonb_array_elements(p.doc->'blocks') AS a(b)
   WHERE b->>'kind'='image' AND NOT EXISTS(
    SELECT FROM wp_image_routes r JOIN wp_image_owners o USING(path_hash)
     WHERE r.path=b->>'variant' AND r.action='keep' AND o.media_id=(b->>'asset')::bigint
       AND o.width>0 AND o.height>0 AND o.kind<>'original'))
 OR EXISTS(SELECT FROM planned p,LATERAL unnest(p.keys) AS k(hash)
   LEFT JOIN wp_image_routes r ON r.path_hash=k.hash LEFT JOIN wp_offloaded f USING(object_key)
   WHERE r.path_hash IS NULL OR r.action<>'keep' OR f.object_key IS NOT NULL)
 THEN RAISE EXCEPTION 'Article block or media reference mismatch'; END IF;
END$$;

-- Even a statement that writes zero rows fires the cache invalidation
-- triggers. Never run the write section for a verified complete replay.
SELECT EXISTS(SELECT FROM planned WHERE fresh) AS needs_articles \gset
\if :needs_articles
INSERT INTO articles(id,created_at,changed_at,published_at,live_path)
 SELECT id,published,modified,published,path FROM planned WHERE fresh;
INSERT INTO versions(article_id,rev,doc,action,saved_at)
 SELECT id,1,version_one,'import',modified FROM planned WHERE fresh;
INSERT INTO paths(path,article_id,active) SELECT path,id,true FROM planned WHERE fresh;
INSERT INTO wp_imports(article_id,guid,source_digest) SELECT id,guid,digest FROM planned WHERE fresh;
INSERT INTO wp_blocks(article_id,token,source,projection)
 SELECT id,token,source,projection FROM blocks JOIN planned USING(id) WHERE fresh;
\endif
CREATE TEMP TABLE notes ON COMMIT DROP AS
 SELECT id AS article_id,content_review,search_review,
 jsonb_strip_nulls(jsonb_build_object(
    'focus',CASE WHEN coalesce(version_one->>'focus','')='' THEN nullif(doc->>'focus','') END,
    'seoDescription',CASE WHEN coalesce(version_one->>'seoDescription','')='' THEN nullif(doc->>'seoDescription','') END
 )) AS defaults
 FROM planned;
-- Preserve the ability to complete an older import with no auxiliary rows.
SELECT EXISTS(SELECT FROM planned p LEFT JOIN wp_reconciliation n ON n.article_id=p.id
 LEFT JOIN wp_sitemap_images w ON w.article_id=p.id
 WHERE n.article_id IS NULL OR w.article_id IS NULL) AS needs_notes \gset
\if :needs_notes
INSERT INTO wp_reconciliation(article_id,content_review,search_review,defaults)
 SELECT * FROM notes ON CONFLICT DO NOTHING;
INSERT INTO wp_sitemap_images(article_id,signature,images)
 SELECT id,sitemap_assets(version_one),images FROM planned ON CONFLICT DO NOTHING;
\endif
\if :needs_articles
UPDATE articles a SET head=1,live=1 FROM planned p WHERE a.id=p.id AND p.fresh AND a.head IS NULL;
\endif
DO $$BEGIN
 IF EXISTS(SELECT * FROM notes EXCEPT SELECT n.* FROM wp_reconciliation n JOIN planned p ON p.id=n.article_id)
 OR EXISTS(SELECT id,sitemap_assets(version_one),images FROM planned
    EXCEPT SELECT w.* FROM wp_sitemap_images w JOIN planned p ON p.id=w.article_id)
 OR EXISTS(SELECT FROM planned p WHERE fresh AND
    (NOT EXISTS (SELECT FROM reader_index r WHERE r.id=p.id AND r.live=1)
     OR EXISTS (SELECT FROM events e WHERE e.article_id=p.id)))
 THEN RAISE EXCEPTION 'Unexpected change to metadata, image map, indexing or dispatch'; END IF;
END$$;
SELECT count(*) FROM planned WHERE fresh;
COMMIT;
