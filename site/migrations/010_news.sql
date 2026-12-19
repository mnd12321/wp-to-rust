BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;

-- Use the original publication instant. Editing a story does not make it new again.
-- Supplied time is a database expression on HTTP requests and fixed only in offline tests.
CREATE OR REPLACE FUNCTION sitemap_news(as_of timestamptz)
 RETURNS SETOF sitemap_entries LANGUAGE sql STABLE STRICT SECURITY INVOKER AS $$
 SELECT * FROM public.sitemap_entries
 WHERE published_at>as_of-interval '48 hours' AND published_at<=as_of
$$;
REVOKE EXECUTE ON FUNCTION sitemap_news(timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sitemap_news(timestamptz) TO newsroom;
COMMIT;
