BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- This row changes *with* each public write. Rollback never advances the fence.
CREATE TABLE IF NOT EXISTS reader_freshness (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 epoch bigint NOT NULL DEFAULT 1 CHECK(epoch>0),
 enabled boolean NOT NULL DEFAULT true,
 version integer NOT NULL DEFAULT 1 CHECK(version>0)
);
INSERT INTO reader_freshness DEFAULT VALUES ON CONFLICT DO NOTHING;
CREATE INDEX IF NOT EXISTS next_reader_publication ON articles(published_at DESC)
 WHERE live IS NOT NULL AND NOT in_trash;
GRANT SELECT,UPDATE(enabled,version) ON reader_freshness TO newsroom;

CREATE OR REPLACE FUNCTION reader_changed() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 UPDATE public.reader_freshness SET epoch=epoch+1 WHERE singleton;
 RETURN NULL;
END$$;
REVOKE ALL ON FUNCTION reader_changed() FROM PUBLIC,newsroom;

-- Changes to draft heads, attachment uploads and pending scheduler times
-- alone don't change the edition readers can see.
CREATE OR REPLACE TRIGGER reader_edition
 AFTER UPDATE OF live,live_path,published_at,in_trash OR DELETE OR TRUNCATE ON articles
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();
CREATE OR REPLACE TRIGGER reader_fence
 AFTER UPDATE OF enabled,version ON reader_freshness
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();
CREATE OR REPLACE TRIGGER reader_photo
 AFTER UPDATE OR DELETE OR TRUNCATE ON media
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();
DO $$DECLARE relation_name text;
BEGIN
 FOREACH relation_name IN ARRAY ARRAY[
  'reader_index','reader_authors','reader_tags','discussion_settings','reader_comments',
  'attachment_discussions','publisher_identity','info_pages','wp_reconciliation',
  'wp_figure_blocks','wp_videos','wp_image_owners','media_variants','paths'
 ] LOOP
  EXECUTE format('CREATE OR REPLACE TRIGGER reader_side_effect
    AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.%I
    FOR EACH STATEMENT EXECUTE FUNCTION public.reader_changed()',relation_name);
 END LOOP;
END$$;
COMMIT;
