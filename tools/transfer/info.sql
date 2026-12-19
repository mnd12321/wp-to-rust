BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
SELECT pg_advisory_xact_lock(289222752);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE imported ON COMMIT DROP AS
 SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS data FROM raw;
CREATE TEMP TABLE proposed ON COMMIT DROP AS
 SELECT (p->>'id')::bigint AS id,p->>'path' AS path,(p->>'published')::timestamptz AS published,
 (p->>'modified')::timestamptz AS modified,p->>'image' AS image,p->'contents' AS contents
 FROM imported, LATERAL jsonb_array_elements(data->'pages') AS p;
CREATE TEMP TABLE location ON COMMIT DROP AS
 SELECT data->'location'->>'kml' AS kml,(data->'location'->>'modified')::timestamptz AS modified FROM imported;
DO $$ BEGIN
 IF (SELECT count(DISTINCT path) FROM proposed)<>6 OR (SELECT count(*) FROM proposed)<>6 OR
   (SELECT count(*) FROM location)<>1 OR EXISTS (
     SELECT h FROM imported, LATERAL jsonb_array_elements(data->'pages') p,
      LATERAL jsonb_array_elements_text(p->'references') h
     EXCEPT SELECT path_hash FROM wp_image_routes)
 THEN RAISE EXCEPTION 'Missing information pages or image paths'; END IF;
END $$;
WITH pages AS(
 INSERT INTO info_pages(id,path,published,modified,image,contents) SELECT * FROM proposed
 ON CONFLICT DO NOTHING RETURNING 1
), place AS(
 INSERT INTO info_location(kml,modified) SELECT * FROM location ON CONFLICT DO NOTHING RETURNING 1
) SELECT (SELECT count(*) FROM pages)+(SELECT count(*) FROM place);
DO $$ BEGIN
 IF EXISTS (SELECT * FROM proposed EXCEPT SELECT id,path,published,modified,image,contents FROM info_pages)
 OR EXISTS (SELECT * FROM location EXCEPT SELECT kml,modified FROM info_location)
 THEN RAISE EXCEPTION 'Conflicting information page evidence'; END IF;
END $$;
COMMIT;
