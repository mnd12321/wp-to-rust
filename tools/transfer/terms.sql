BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
SELECT pg_advisory_xact_lock(608583124);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE incoming ON COMMIT DROP AS
 SELECT (d->>'id')::bigint AS id,d->>'kind' AS kind,d->>'name' AS name,d->>'slug' AS slug
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb d FROM raw) s;
DO $$ BEGIN
 IF EXISTS(SELECT FROM incoming WHERE id NOT BETWEEN 1 AND 199999999)
 OR (SELECT count(*) FROM incoming)<>(SELECT count(DISTINCT id) FROM incoming)
 OR EXISTS(SELECT name,slug FROM incoming WHERE kind='post_tag' EXCEPT SELECT name,slug FROM reader_tags)
 THEN RAISE EXCEPTION 'Invalid term identity or unmapped public tag'; END IF;
END $$;
WITH inserted AS (
 INSERT INTO automation_terms(id,kind,name,slug) SELECT id,kind,name,slug FROM incoming
 ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM inserted;
DO $$ BEGIN
 IF EXISTS(SELECT * FROM incoming EXCEPT SELECT id,kind,name,slug FROM automation_terms)
 THEN RAISE EXCEPTION 'Existing term changed. Stop and reconcile.'; END IF;
END $$;
COMMIT;
