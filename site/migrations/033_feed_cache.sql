BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
    RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;
-- Channel settings and historic picture order affect XML without changing a story revision.
DO $$DECLARE item text;
BEGIN
 FOREACH item IN ARRAY ARRAY['distribution_changes','wp_imports','wp_sitemap_images'] LOOP
    EXECUTE format('CREATE OR REPLACE TRIGGER reader_side_effect
        AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.%I
        FOR EACH STATEMENT EXECUTE FUNCTION public.reader_changed()',item);
 END LOOP;
END$$;
COMMIT;
