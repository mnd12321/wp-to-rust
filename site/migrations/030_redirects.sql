BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- Only a local article ID can be selected, never an arbitrary Location.
-- Publication paths take priority, even after the owner is withdrawn.
CREATE TABLE IF NOT EXISTS reader_redirects(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source text UNIQUE NOT NULL CHECK(
  source ~ '^/(economy|car|realestate|society|military|news|finance|international|entertainment|biz|headline|ai|uncategorized)/([a-zA-Z0-9_-]|%[89a-f][0-9a-f])+/$'
  AND source !~ '/(amp|feed|attachment|embed)/$' AND length(source)<=640),
 article_id bigint NOT NULL REFERENCES articles(id),
 enabled boolean NOT NULL DEFAULT true,
 version integer NOT NULL DEFAULT 1 CHECK(version>0),
 changed timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS redirect_targets ON reader_redirects(article_id) WHERE enabled;
CREATE INDEX IF NOT EXISTS redirect_recent ON reader_redirects(changed DESC,id DESC);
CREATE TABLE IF NOT EXISTS redirect_history(
 rule_id bigint NOT NULL REFERENCES reader_redirects(id),
 version integer NOT NULL CHECK(version>0),
 article_id bigint NOT NULL REFERENCES articles(id),
 enabled boolean NOT NULL,
 changed timestamptz NOT NULL,
 by_member boolean NOT NULL,
 PRIMARY KEY(rule_id,version)
);
GRANT SELECT,INSERT,UPDATE(article_id,version,enabled,changed) ON reader_redirects TO newsroom;
GRANT SELECT,INSERT ON redirect_history TO newsroom;
CREATE OR REPLACE TRIGGER reader_side_effect
 AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON reader_redirects
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();

ALTER TABLE delivery_changes DROP CONSTRAINT IF EXISTS delivery_changes_cause_check;
ALTER TABLE delivery_changes ADD CONSTRAINT delivery_changes_cause_check
 CHECK(cause IN ('published','withdrawn','comment','feed','media','redirect'));
COMMIT;
