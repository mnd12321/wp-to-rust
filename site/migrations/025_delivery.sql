BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- A public photo's metadata can affect imported and staff publications alike.
-- live_assets intentionally tracks only staff uploads for access control.
CREATE INDEX IF NOT EXISTS delivery_assets ON versions USING gin (sitemap_assets(doc));

-- A rehearsal has no endpoint, key, HTTP client or mode switch. Only new
-- editorial operations create intents; archive and scheduling writes do not.
CREATE TABLE IF NOT EXISTS delivery_changes(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 cause text NOT NULL CHECK(cause IN ('published','withdrawn','comment','feed','media')),
 subject bigint NOT NULL CHECK(subject>0),
 revision int NOT NULL CHECK(revision>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(cause,subject,revision)
);
CREATE TABLE IF NOT EXISTS delivery_jobs(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 endpoint text NOT NULL CHECK(endpoint IN ('purge','indexnow')),
 path text NOT NULL CHECK(octet_length(path) BETWEEN 1 AND 2048 AND path ~ '^/([A-Za-z0-9_%./~-]*)([?]amp=1)?$'
    AND path NOT LIKE '%//%' AND path !~ '(^|/)[.]{1,2}(/|$)' AND path !~ '^/(desk|api|preview|wp-json|wp-admin)(/|$)'
    AND path !~* '%(00|2f|5c)'),
 generation bigint NOT NULL DEFAULT 1 CHECK(generation>0),
 change_id bigint NOT NULL REFERENCES delivery_changes,
 state text NOT NULL CHECK(state IN ('queued','retry','failed','captured')),
 due timestamptz, attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
 updated timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(endpoint,path),
 CHECK((state IN ('queued','retry'))=(due IS NOT NULL)),
 CHECK(endpoint='purge' OR path ~ '^/[a-z]+/[^/?]+/$')
);
CREATE INDEX IF NOT EXISTS ready_delivery ON delivery_jobs(endpoint,due,id) WHERE due IS NOT NULL;
CREATE INDEX IF NOT EXISTS recent_delivery ON delivery_jobs(state,updated DESC,id DESC);
CREATE TABLE IF NOT EXISTS delivery_intents(
 change_id bigint NOT NULL REFERENCES delivery_changes,
 job_id bigint NOT NULL REFERENCES delivery_jobs, generation bigint NOT NULL,
 PRIMARY KEY(change_id,job_id), UNIQUE(job_id,generation)
);
CREATE TABLE IF NOT EXISTS delivery_attempts(
 job_id bigint NOT NULL, generation bigint NOT NULL, attempt int NOT NULL CHECK(attempt>0),
 result text NOT NULL CHECK(result IN ('captured','retry','failed')), at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(job_id,generation,attempt),
 FOREIGN KEY(job_id,generation) REFERENCES delivery_intents(job_id,generation)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_mock_capture ON delivery_attempts(job_id,generation) WHERE result='captured';
CREATE TABLE IF NOT EXISTS delivery_retries(
 job_id bigint NOT NULL, generation bigint NOT NULL, attempts int NOT NULL, actor uuid REFERENCES staff_accounts,
 at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(job_id,generation,attempts),
 FOREIGN KEY(job_id,generation) REFERENCES delivery_intents(job_id,generation)
);
GRANT SELECT,INSERT ON delivery_changes,delivery_intents,delivery_attempts,delivery_retries TO newsroom;
GRANT SELECT,INSERT,UPDATE(state,generation,due,attempts,updated,change_id) ON delivery_jobs TO newsroom;
COMMIT;
