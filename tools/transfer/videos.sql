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
CREATE TEMP TABLE imported ON COMMIT DROP AS
 SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS data FROM raw;
CREATE TEMP TABLE upload ON COMMIT DROP AS
 SELECT f->>'path' AS path,(f->>'sha')||'-wp' AS object_key,f->>'sha' AS sha256,(f->>'bytes')::bigint AS byte_count
 FROM (SELECT data->'file' AS f FROM imported) z;
INSERT INTO media_objects(object_key,sha256,byte_count)
 SELECT object_key,sha256,byte_count FROM upload ON CONFLICT DO NOTHING;
INSERT INTO video_files(path,object_key) SELECT path,object_key FROM upload ON CONFLICT DO NOTHING;
CREATE TEMP TABLE validated ON COMMIT DROP AS
 SELECT b.article_id,b.token,p->>'poster' AS poster_hash,p->>'file' AS file_path,p->'info' AS info
 FROM imported,LATERAL jsonb_array_elements(data->'videos') p
 JOIN wp_blocks b ON b.article_id=(p->>'id')::bigint AND b.token=p->>'token'
 JOIN wp_image_routes r ON r.path_hash=p->>'poster' AND r.action='keep'
 JOIN paths u ON u.article_id=b.article_id AND u.path=p->>'path'
 WHERE b.projection->>'kind'='legacy' AND b.projection->>'sourceKey'=b.token
   AND encode(sha256(convert_to(b.source,'UTF8')),'hex')=p->>'source'
   AND ((p->>'file' IS NULL AND b.source LIKE '%<!-- wp:embed %' AND
     strpos(b.source,'https://www.youtube.com/watch?v='||right(p->'info'->>'link',11))>0)
     OR (p->>'file'=(SELECT path FROM upload) AND b.source LIKE '%<!-- wp:video %'
      AND strpos(b.source,p->'info'->>'link')>0));
CREATE UNIQUE INDEX ON validated(article_id,token);
DO $$ BEGIN
 IF (SELECT count(*) FROM upload)<>1 OR
    EXISTS(SELECT * FROM upload EXCEPT SELECT path,object_key,sha256,byte_count FROM video_files JOIN media_objects USING(object_key))
    OR (SELECT count(*) FROM validated)<>(SELECT jsonb_array_length(data->'videos') FROM imported)
    OR (SELECT count(file_path) FROM validated)<>1
 THEN RAISE EXCEPTION 'Source clip, identifier or poster not confirmed'; END IF;
END $$;
WITH inserted AS (
 INSERT INTO wp_videos(article_id,token,poster_hash,file_path,info) SELECT * FROM validated
 ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM inserted;
DO $$ BEGIN
 IF EXISTS (SELECT * FROM validated EXCEPT SELECT article_id,token,poster_hash,file_path,info FROM wp_videos)
 THEN RAISE EXCEPTION 'A video binding already exists with different metadata'; END IF;
END $$;
COMMIT;
