-- A new source row must not overwrite an editor's correction or reuse a different post ID.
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
CREATE TEMP TABLE incoming ON COMMIT DROP AS
 SELECT (j->>'id')::bigint AS id, j->>'path' AS path, j->>'thumb' AS thumb, j
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw) q;
CREATE UNIQUE INDEX ON incoming(id);
CREATE TEMP TABLE matched ON COMMIT DROP AS
 SELECT i.*,m.sha256,r.mime FROM incoming i JOIN wp_image_routes r ON r.path=i.path
 JOIN media_objects m USING(object_key)
 WHERE EXISTS(SELECT FROM wp_image_owners o WHERE o.path_hash=r.path_hash AND o.media_id=i.id AND o.kind='full')
 AND EXISTS(SELECT FROM wp_image_routes t JOIN wp_image_owners o USING(path_hash)
   WHERE t.path=i.thumb AND o.media_id=i.id AND o.kind<>'original');
DO $$BEGIN
 IF (SELECT count(*) FROM matched)<>(SELECT count(*) FROM raw)
    OR EXISTS(SELECT FROM matched JOIN articles USING(id)) THEN RAISE EXCEPTION 'Incomplete routes or ID clash';END IF;
 IF EXISTS(SELECT FROM matched i JOIN media m USING(id)
       WHERE m.path<>i.path OR m.digest<>i.sha256 OR m.mime<>i.mime OR m.width<>(i.j->>'width')::int OR m.height<>(i.j->>'height')::int
        OR (m.wp_source AND m.thumb<>i.thumb))
 THEN RAISE EXCEPTION 'Changing an existing photo requires an explicit new version'; END IF;
END$$;
WITH inserted AS (
 INSERT INTO media(id,filename,digest,path,thumb,mime,width,height,alt,caption,credit,description,created_at,wp_source)
 SELECT id,j->>'filename',sha256,path,thumb,mime,(j->>'width')::int,(j->>'height')::int,
  coalesce(j->>'alt',''),coalesce(j->>'caption',''),coalesce(j->>'credit',''),coalesce(j->>'description',''),
  (j->>'created')::timestamptz,true FROM matched ON CONFLICT(id) DO NOTHING RETURNING 1
) SELECT count(*) FROM inserted;
COMMIT;
