-- Destination transaction. COPY contains hex-encoded JSON, never SQL fragments.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Not the private destination'; END IF;
END$$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE proposed ON COMMIT DROP AS
SELECT j->>'key' AS object_key,j->>'digest' AS sha256,(j->>'size')::bigint AS byte_count,
       j->>'mime' AS mime, j->>'path' AS path,j->>'fingerprint' AS path_hash,
       j->>'action' AS action, j->>'receipt' AS manifest,j->'owners' AS owners
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw) q;
CREATE UNIQUE INDEX ON proposed(path_hash);
CREATE INDEX ON proposed(object_key);
ANALYZE proposed;
DO $$BEGIN
 IF to_regclass('public.wp_recovered') IS NOT NULL THEN
   IF EXISTS(SELECT FROM proposed JOIN wp_recovered USING(path_hash)) THEN
     RAISE EXCEPTION 'A recovered URL already has verified content'; END IF;
 END IF;
 IF EXISTS (SELECT FROM proposed WHERE object_key IS NULL
   OR (right(object_key,3)='-wp' AND object_key<>sha256||'-wp')
   OR (manifest IS NOT NULL AND action NOT IN ('original','review'))) THEN
    RAISE EXCEPTION 'No verification or unsupported placement'; END IF;
 -- Keep the URL bound inside the union view. Otherwise a nested loop can
 -- compare every proposed address with every registered alias.
 IF EXISTS (SELECT FROM proposed p CROSS JOIN LATERAL
   (SELECT object_key,mime FROM media_files WHERE path=p.path OFFSET 0) f
   WHERE p.object_key<>f.object_key OR p.mime<>f.mime) THEN
   RAISE EXCEPTION 'URL conflicts with existing immutable media'; END IF;
 IF EXISTS(SELECT FROM proposed GROUP BY object_key HAVING count(DISTINCT coalesce(manifest,''))>1) THEN
   RAISE EXCEPTION 'Multiple locations for one object'; END IF;
END$$;
INSERT INTO media_objects(object_key,sha256,byte_count)
 SELECT DISTINCT object_key,sha256,byte_count FROM proposed ON CONFLICT DO NOTHING;
DO $$BEGIN
 IF EXISTS(SELECT FROM proposed p LEFT JOIN media_objects m USING(object_key)
   WHERE m.sha256 IS DISTINCT FROM p.sha256 OR m.byte_count IS DISTINCT FROM p.byte_count) THEN
   RAISE EXCEPTION 'Content differs from registered bytes'; END IF;
END$$;
WITH inserted AS (
 INSERT INTO wp_image_routes(path_hash,path,object_key,mime,action)
 SELECT path_hash,path,object_key,mime,action FROM proposed ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM inserted;
CREATE TEMP TABLE owners ON COMMIT DROP AS
 SELECT p.path_hash,(o->>0)::bigint AS media_id,o->>1 AS kind,
        (o->>2)::int AS width,(o->>3)::int AS height
 FROM proposed p CROSS JOIN LATERAL jsonb_array_elements(p.owners) o;
ANALYZE owners;
INSERT INTO wp_image_owners SELECT DISTINCT * FROM owners ON CONFLICT DO NOTHING;
INSERT INTO wp_offloaded(object_key,manifest)
 SELECT DISTINCT object_key,manifest FROM proposed WHERE manifest IS NOT NULL ON CONFLICT DO NOTHING;
DO $$BEGIN
 IF EXISTS(SELECT FROM proposed p LEFT JOIN wp_image_routes r USING(path_hash)
     WHERE r.path_hash IS NULL OR (r.path,r.object_key,r.mime,r.action)
       IS DISTINCT FROM (p.path,p.object_key,p.mime,p.action))
   OR EXISTS(SELECT FROM owners o LEFT JOIN wp_image_owners w USING(path_hash,media_id,kind)
     WHERE w.path_hash IS NULL OR (o.width,o.height) IS DISTINCT FROM (w.width,w.height))
   OR EXISTS(SELECT FROM proposed p LEFT JOIN wp_offloaded o USING(object_key)
     WHERE p.manifest IS DISTINCT FROM o.manifest)
   OR EXISTS(SELECT FROM proposed p JOIN wp_offloaded o USING(object_key)
     JOIN wp_image_routes r USING(object_key) WHERE r.action IN ('keep','hold')) THEN
   RAISE EXCEPTION 'Import would remap a URL, an owner or a live object';
 END IF;
END$$;
COMMIT;
