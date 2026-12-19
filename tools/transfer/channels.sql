BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
SELECT pg_advisory_xact_lock(289222751);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE verified ON COMMIT DROP AS
 SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb AS profile FROM raw;
WITH inserted AS(
 INSERT INTO channel_config(profile) SELECT profile FROM verified ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM inserted;
DO $$ BEGIN
 IF (SELECT count(*) FROM verified)<>1 OR
 EXISTS (SELECT profile FROM verified EXCEPT SELECT profile FROM channel_config)
 THEN RAISE EXCEPTION 'Conflicting publisher profile'; END IF;
END $$;
COMMIT;
