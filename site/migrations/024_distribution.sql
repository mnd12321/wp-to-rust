BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- Only the effective setting is public to feed generation. Historical decisions
-- remain available to the staff responsible for the partner feed.
CREATE TABLE IF NOT EXISTS distribution_changes(
 article_id bigint NOT NULL, version int NOT NULL CHECK(version>0),
 live int NOT NULL, actor uuid REFERENCES staff_accounts,
 at timestamptz NOT NULL DEFAULT clock_timestamp(),
 mode text NOT NULL CHECK(mode IN ('default','expire','remove')),
 headline text NOT NULL DEFAULT '' CHECK(char_length(headline)<=300
    AND headline !~ '[[:cntrl:]<>]' AND (mode<>'remove' OR headline='')),
 FOREIGN KEY(article_id,live) REFERENCES versions(article_id,rev),
 PRIMARY KEY(article_id,version)
);
CREATE INDEX IF NOT EXISTS distribution_latest ON distribution_changes(article_id,version DESC);
CREATE OR REPLACE VIEW feed_rules WITH (security_invoker=true) AS
 SELECT DISTINCT ON (article_id) article_id,version,live,at,mode,headline
 FROM distribution_changes ORDER BY article_id,version DESC;
GRANT SELECT,INSERT ON distribution_changes TO newsroom;
GRANT SELECT ON feed_rules TO newsroom;
COMMIT;
