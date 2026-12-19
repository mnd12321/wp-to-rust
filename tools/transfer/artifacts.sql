BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE archive ON COMMIT DROP AS
 SELECT j->>'fingerprint' path_hash,j->>'path' path,j->>'mime' mime,
        decode(j->>'data','hex') AS content,j->>'sha' sha256,j->'owners' AS owners
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS j FROM raw) src;
CREATE UNIQUE INDEX ON archive(path_hash);
WITH added AS (INSERT INTO wp_static_responses SELECT * FROM archive
 ON CONFLICT DO NOTHING RETURNING 1) SELECT count(*) FROM added;
DO $$BEGIN
 IF EXISTS (SELECT FROM archive p LEFT JOIN wp_static_responses r USING(path_hash)
   WHERE (p.path,p.mime,p.content,p.sha256,p.owners) IS DISTINCT FROM
    (r.path,r.mime,r.content,r.sha256,r.owners))
  OR EXISTS (SELECT FROM archive p JOIN wp_image_routes r USING(path_hash))
  OR EXISTS (SELECT FROM archive p JOIN media_files r USING(path))
  THEN RAISE EXCEPTION 'Static response collision'; END IF;
END$$;
COMMIT;
