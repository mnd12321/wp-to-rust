-- Immutable evidence for imported posts. Missing durable routes block the entire batch.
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
CREATE TEMP TABLE documents ON COMMIT DROP AS
 SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS j FROM raw;
CREATE TEMP TABLE verified ON COMMIT DROP AS
 SELECT w.article_id,sitemap_assets(v.doc) AS signature,
   ARRAY(SELECT jsonb_array_elements_text(j->'images')) AS images
 FROM documents d
 JOIN wp_imports w ON w.article_id=(d.j->>'id')::bigint AND w.source_digest=d.j->>'digest'
 JOIN versions v ON v.article_id=w.article_id AND v.rev=1 AND v.action='import'
 WHERE d.j->>'path'='/'||(v.doc->>'category')||'/'||(v.doc->>'slug')||'/'
 AND v.saved_at=(d.j->>'modified')::timestamptz
 AND jsonb_array_length(j->'images')=jsonb_array_length(j->'keys');
CREATE UNIQUE INDEX ON verified(article_id);
DO $$BEGIN
 IF (SELECT count(*) FROM verified)<>(SELECT count(*) FROM raw)
 OR EXISTS(SELECT 1 FROM documents, LATERAL jsonb_array_elements_text(j->'keys') k(h)
   LEFT JOIN wp_image_routes r ON r.path_hash=k.h
   LEFT JOIN wp_offloaded o ON o.object_key=r.object_key
   WHERE r.path_hash IS NULL OR r.action<>'keep' OR o.object_key IS NOT NULL)
 THEN RAISE EXCEPTION 'Article or retained image route missing'; END IF;
END$$;
WITH added AS(
 INSERT INTO wp_sitemap_images SELECT * FROM verified ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM added;
DO $$ BEGIN
 IF EXISTS (SELECT * FROM verified EXCEPT SELECT * FROM wp_sitemap_images)
 THEN RAISE EXCEPTION 'Conflicting image sitemap evidence'; END IF;
END $$;
COMMIT;
