BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
SELECT pg_advisory_xact_lock(56870330);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE verified ON COMMIT DROP AS
 SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS profile FROM raw;
DO $$ BEGIN
 IF (SELECT count(*) FROM verified)<>1 OR NOT EXISTS(
   SELECT FROM verified v JOIN wp_image_owners o ON o.path_hash=v.profile->>'key'
   JOIN wp_image_routes r ON r.path_hash=o.path_hash
   WHERE o.width=512 AND o.height=512 AND r.mime IN ('image/jpeg','image/png','image/webp')
    AND r.path_hash=encode(sha256(convert_to(normalize(substring(v.profile->>'logo' from 21),NFC),'UTF8')),'hex')
 ) THEN RAISE EXCEPTION 'Missing or conflicting publisher logo'; END IF;
END $$;
WITH inserted AS (
 INSERT INTO publisher_identity(logo_key,profile) SELECT profile->>'key',profile FROM verified
 ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM inserted;
DO $$ BEGIN
 IF EXISTS(SELECT profile FROM verified EXCEPT SELECT profile FROM publisher_identity)
 THEN RAISE EXCEPTION 'Conflicting publisher profile'; END IF;
END $$;
COMMIT;
