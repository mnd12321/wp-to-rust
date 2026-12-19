-- No service credential is provisioned by a migration. No publishing role here.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required';
 END IF;
END $$;
CREATE TABLE IF NOT EXISTS automation_sources(
 id uuid PRIMARY KEY,
 byline text NOT NULL CHECK(char_length(byline) BETWEEN 1 AND 80),
 origin text NOT NULL CHECK(origin IN ('http://127.0.0.1:4281','http://127.0.0.1:4280')),
 paused boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS automation_keys(
 digest text PRIMARY KEY CHECK(digest ~ '^[a-f0-9]{64}$'),
 source_id uuid NOT NULL REFERENCES automation_sources,
 ability text NOT NULL CHECK(ability IN ('draft','photo')),
 expires timestamptz NOT NULL,
 disabled boolean NOT NULL DEFAULT false
);
CREATE OR REPLACE FUNCTION automation_auth(k text) RETURNS TABLE(
 source_id text,ability text,byline text,origin text,paused boolean
) LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT a.id::text,c.ability,a.byline,a.origin,a.paused
 FROM public.automation_keys c JOIN public.automation_sources a ON c.source_id=a.id
 WHERE c.digest=k AND NOT c.disabled AND c.expires>clock_timestamp() FOR SHARE OF a,c
$$;
REVOKE ALL ON FUNCTION automation_auth(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION automation_auth(text) TO newsroom;
CREATE TABLE IF NOT EXISTS automation_terms(
 id bigint PRIMARY KEY DEFAULT nextval('content_id') CHECK(id>0),
 kind text NOT NULL CHECK(kind IN ('category','post_tag')),
 name text NOT NULL CHECK(char_length(name) BETWEEN 1 AND 150),
 slug text NOT NULL CHECK(char_length(slug) BETWEEN 1 AND 640 AND slug NOT IN ('.','..') AND slug ~ '^([a-zA-Z0-9._-]|%[a-f0-9]{2})+$'),
 UNIQUE(kind,slug),CHECK(id<200000000 OR kind='post_tag')
);
CREATE UNIQUE INDEX IF NOT EXISTS automation_term_name ON automation_terms(kind,lower(name));
CREATE OR REPLACE FUNCTION automation_tag() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF NEW.kind='post_tag' AND NEW.id>=200000000 THEN
   INSERT INTO public.reader_tags(slug,name) VALUES(NEW.slug,NEW.name) ON CONFLICT DO NOTHING;
   IF NOT EXISTS(SELECT FROM public.reader_tags WHERE slug=NEW.slug AND name=NEW.name) THEN
     RAISE EXCEPTION 'Conflicting public tag' USING ERRCODE='23505';
   END IF;
 END IF;
 RETURN NEW;
END$$;
REVOKE ALL ON FUNCTION automation_tag() FROM PUBLIC;
CREATE OR REPLACE TRIGGER register_auto_tag AFTER INSERT ON automation_terms
 FOR EACH ROW EXECUTE FUNCTION automation_tag();
GRANT SELECT,INSERT(kind,name,slug) ON automation_terms TO newsroom;

CREATE TABLE IF NOT EXISTS automation_jobs(
 article_id bigint PRIMARY KEY REFERENCES articles,
 source_id uuid NOT NULL REFERENCES automation_sources,
 job uuid NOT NULL,
 expected int NOT NULL CHECK(expected BETWEEN 0 AND 24),
 serial int NOT NULL DEFAULT 1 CHECK(serial>0),
 draft_hash text NOT NULL CHECK(draft_hash ~ '^[a-f0-9]{64}$'),
 receipt jsonb NOT NULL,
 state text NOT NULL CHECK(state IN ('waiting','ready','proposal','manual','kept','merged')),
 created_at timestamptz NOT NULL DEFAULT now(),
 changed_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_id,job)
);
CREATE INDEX IF NOT EXISTS automation_queue ON automation_jobs(state,changed_at DESC);
CREATE TABLE IF NOT EXISTS automation_photos(
 article_id bigint NOT NULL REFERENCES automation_jobs, position int NOT NULL CHECK(position BETWEEN 1 AND 24),
 media_id bigint NOT NULL REFERENCES media, fingerprint text NOT NULL CHECK(fingerprint ~ '^[a-f0-9]{64}$'),
 receipt jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(article_id,position)
);
CREATE INDEX IF NOT EXISTS automation_assets ON automation_photos(media_id);
CREATE TABLE IF NOT EXISTS automation_results(
 article_id bigint PRIMARY KEY REFERENCES automation_jobs,
 fingerprint text NOT NULL CHECK(fingerprint ~ '^[a-f0-9]{64}$'),
 proposed boolean NOT NULL, doc jsonb NOT NULL, receipt jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
-- Append-only local evidence of draft, delivery and decisions. No external destination.
CREATE TABLE IF NOT EXISTS automation_history(
 article_id bigint NOT NULL REFERENCES automation_jobs,
 serial int NOT NULL, revision int NOT NULL,
 action text NOT NULL CHECK(action IN ('draft','photo','complete','proposed','manual','keep','append')),
 actor uuid REFERENCES staff_accounts(id), recorded_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(article_id,serial), FOREIGN KEY(article_id,revision) REFERENCES versions(article_id,rev)
);
GRANT SELECT,INSERT ON automation_jobs,automation_photos,automation_results,automation_history TO newsroom;
GRANT UPDATE(serial,state,changed_at) ON automation_jobs TO newsroom;
COMMIT;
