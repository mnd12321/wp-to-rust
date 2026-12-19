-- A draft insertion runs update_reader_index(), including an empty DELETE.
-- Statement triggers also run for zero rows. A no-op must not evict the site.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;
CREATE OR REPLACE FUNCTION reader_rows_deleted() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF EXISTS(SELECT FROM removed) THEN
   UPDATE public.reader_freshness SET epoch=epoch+1 WHERE singleton;
 END IF;
 RETURN NULL;
END$$;
REVOKE ALL ON FUNCTION reader_rows_deleted() FROM public,newsroom;

CREATE OR REPLACE TRIGGER reader_side_effect
 AFTER INSERT OR UPDATE OR TRUNCATE ON reader_index
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();
CREATE OR REPLACE TRIGGER reader_index_removed
 AFTER DELETE ON reader_index REFERENCING OLD TABLE AS removed
 FOR EACH STATEMENT EXECUTE FUNCTION reader_rows_deleted();
COMMIT;
