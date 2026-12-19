BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;
-- Feed and sitemap publication times are not interchangeable. Article maps
-- follow saved time, breaking ties by article ID even for imported revisions.
CREATE INDEX IF NOT EXISTS sitemap_version_order ON versions(saved_at DESC,article_id DESC,rev);
COMMIT;
