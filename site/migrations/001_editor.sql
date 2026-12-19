\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
    RAISE EXCEPTION 'This migration only runs on the isolated dev database'; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='newsroom') THEN CREATE ROLE newsroom LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE; END IF;
END$$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE econdev FROM PUBLIC;
GRANT CONNECT ON DATABASE econdev TO newsroom;
CREATE SEQUENCE IF NOT EXISTS content_id START 200000000;
CREATE TABLE IF NOT EXISTS articles(
 id bigint PRIMARY KEY DEFAULT nextval('content_id'), head int, live int, planned int, due timestamptz,
 live_path text, published_at timestamptz, changed_at timestamptz NOT NULL DEFAULT now(),
 created_at timestamptz NOT NULL DEFAULT now(), in_trash boolean NOT NULL DEFAULT false,
 CHECK((planned IS NULL)=(due IS NULL)),
 CHECK(live IS NULL OR (published_at IS NOT NULL AND live_path IS NOT NULL)),
 CHECK(NOT in_trash OR (live IS NULL AND planned IS NULL))
);
CREATE TABLE IF NOT EXISTS versions(
 article_id bigint REFERENCES articles(id) NOT NULL,
 rev int NOT NULL CHECK(rev>=1), doc jsonb NOT NULL CHECK(jsonb_typeof(doc)='object'),
 action text NOT NULL, saved_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(article_id,rev)
);
DO $$DECLARE col text;
BEGIN
 FOREACH col IN ARRAY ARRAY['head','live','planned'] LOOP
  IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='articles'::regclass AND conname=col||'_version') THEN
   EXECUTE format('ALTER TABLE articles ADD CONSTRAINT %I FOREIGN KEY (id,%I) REFERENCES versions(article_id,rev)',col||'_version',col);
  END IF;
 END LOOP;
END$$;
CREATE TABLE IF NOT EXISTS paths(
 path text PRIMARY KEY CHECK(path ~ '^/[^/]+/[^/]+/$'), article_id bigint NOT NULL REFERENCES articles(id), active boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS media(
 id bigint PRIMARY KEY DEFAULT nextval('content_id'), filename text NOT NULL, digest text UNIQUE NOT NULL,
 path text UNIQUE NOT NULL, thumb text NOT NULL, mime text NOT NULL, width int NOT NULL CHECK(width>0),height int NOT NULL CHECK(height>0),
 alt text NOT NULL DEFAULT '', caption text NOT NULL DEFAULT '', credit text NOT NULL DEFAULT '', description text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(), version int NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS wp_blocks(
 article_id bigint NOT NULL REFERENCES articles(id), token text NOT NULL, source text NOT NULL, projection jsonb NOT NULL, PRIMARY KEY(article_id,token)
);
CREATE TABLE IF NOT EXISTS events(
 id bigserial PRIMARY KEY, article_id bigint NOT NULL, rev int NOT NULL, action text NOT NULL, recorded_at timestamptz DEFAULT now(),
 FOREIGN KEY(article_id,rev) REFERENCES versions(article_id,rev), UNIQUE(article_id,rev,action)
);
CREATE TABLE IF NOT EXISTS requests(
 id uuid PRIMARY KEY, input_hash text NOT NULL, result jsonb NOT NULL, registered_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS due_plans ON articles(due) WHERE planned IS NOT NULL;
CREATE INDEX IF NOT EXISTS live_date ON articles(published_at DESC,id DESC) WHERE live IS NOT NULL;
CREATE INDEX IF NOT EXISTS last_change ON articles(changed_at DESC);
CREATE INDEX IF NOT EXISTS media_recent ON media(created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS paths_by_id ON paths(article_id);
GRANT USAGE ON SCHEMA public TO newsroom;
GRANT USAGE ON SEQUENCE content_id,events_id_seq TO newsroom;
GRANT SELECT,INSERT,UPDATE ON articles,paths TO newsroom;
GRANT SELECT,INSERT ON media TO newsroom;
GRANT SELECT,INSERT ON versions,events,requests TO newsroom;
GRANT SELECT ON wp_blocks TO newsroom;
COMMIT;
