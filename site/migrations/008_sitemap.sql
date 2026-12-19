-- Publishing and editing use separate revisions. Discovery follows only the published one.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;

CREATE OR REPLACE FUNCTION sitemap_assets(content jsonb) RETURNS bigint[]
 LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
 SELECT ARRAY(
   SELECT asset FROM (
     SELECT 0 AS ord,(content->>'featured')::bigint AS asset
     UNION ALL
     SELECT position,(b->>'asset')::bigint
     FROM jsonb_array_elements(content->'blocks') WITH ORDINALITY AS blocks(b,position)
     WHERE b->>'kind'='image'
   ) AS input WHERE asset IS NOT NULL ORDER BY ord
 )
$$;

-- Retain the exact original order and URI spelling while the photo selection is unchanged.
CREATE TABLE IF NOT EXISTS wp_sitemap_images (
 article_id bigint PRIMARY KEY REFERENCES wp_imports(article_id),
 signature bigint[] NOT NULL,
 images text[] NOT NULL CHECK(cardinality(images)<=1000)
);
CREATE OR REPLACE VIEW sitemap_entries WITH (security_invoker=true) AS
 SELECT a.id,a.live,a.live_path AS path,a.published_at,v.saved_at AS sort_time,
        greatest(a.published_at,v.saved_at) AS updated
 FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live)
 WHERE NOT a.in_trash AND a.live IS NOT NULL AND a.published_at<=statement_timestamp();
CREATE OR REPLACE VIEW sitemap_byline WITH (security_invoker=true) AS
 SELECT a.path,max(p.updated) AS updated
 FROM reader_authors a JOIN reader_index r USING(byline)
 JOIN sitemap_entries p ON (p.id,p.live)=(r.id,r.live)
 GROUP BY a.path;
GRANT SELECT ON wp_sitemap_images,sitemap_entries,sitemap_byline TO newsroom;
COMMIT;
