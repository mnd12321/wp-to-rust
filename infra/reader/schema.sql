-- Candidate reader for a separately provisioned cluster. Never part of the private
-- server's startup migrations. Execute once on a new, socket-only target.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='4s';
SET LOCAL search_path=pg_catalog;
DO $$
BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>''
    OR current_user<>'postgres' OR NOT EXISTS(SELECT FROM pg_roles WHERE rolname='newsroom'
     AND has_database_privilege(oid,current_database(),'CONNECT') AND has_schema_privilege(oid,'public','USAGE'))
    OR EXISTS(SELECT FROM pg_roles WHERE rolname IN ('econ_reader','econ_projection','econ_intake')) THEN
   RAISE EXCEPTION 'Requires an isolated database and fresh reader roles';
 END IF;
END $$;
CREATE ROLE econ_projection NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE econ_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 12;
ALTER ROLE econ_reader SET search_path=pg_catalog,reader;
-- The view barriers give the planner deliberately limited estimates.
-- Avoid spending more CPU compiling an individual lookup than answering it.
ALTER ROLE econ_reader SET jit=off;
ALTER ROLE econ_reader SET default_transaction_read_only=on;
ALTER ROLE econ_reader SET statement_timeout='12s';
ALTER ROLE econ_reader SET lock_timeout='3s';
ALTER ROLE econ_reader SET idle_in_transaction_session_timeout='15s';
REVOKE ALL ON DATABASE econdev FROM PUBLIC;
GRANT CONNECT ON DATABASE econdev TO newsroom,econ_reader;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO newsroom,econ_projection;
-- Preserve only previously effective execute grants for the existing editor.
DO $$ DECLARE fn regprocedure;
BEGIN
 FOR fn IN SELECT oid::regprocedure FROM pg_proc
  WHERE pronamespace='public'::regnamespace AND prokind='f'
   AND has_function_privilege('newsroom',oid,'EXECUTE')
 LOOP
  EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO newsroom',fn);
 END LOOP;
END $$;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.sitemap_assets(jsonb), public.reader_short_terms(text) TO econ_projection;
GRANT SELECT ON public.articles,public.versions,public.paths,public.reader_index,public.reader_authors,
 public.reader_tags,public.reader_freshness,public.reader_redirects,public.wp_reconciliation,
 public.wp_search_reference,public.wp_sitemap_images,public.wp_imports,public.wp_videos,
 public.wp_caption_marks,public.wp_figure_blocks,public.wp_static_responses,public.wp_image_routes,public.wp_image_owners,
 public.wp_offloaded,public.wp_recovered,public.picture_sources,public.video_files,
 public.media,public.media_variants,public.media_objects,public.live_assets,public.discussion_settings,
 public.attachment_discussions,public.distribution_changes,public.channel_config,public.info_pages,
 public.info_location,public.publisher_identity TO econ_projection;
GRANT SELECT (id,article_id,parent,author,content,posted,status,attachment) ON public.reader_comments TO econ_projection;
CREATE SCHEMA reader AUTHORIZATION econ_projection;
SET LOCAL ROLE econ_projection;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
-- No unqualified references into the editor schema. The live revision is the
-- only row a reader can observe, including through old routes and feeds.
CREATE VIEW reader.articles WITH (security_barrier=true) AS
 SELECT id,live,live_path,published_at,in_trash FROM public.articles
 WHERE live IS NOT NULL AND NOT in_trash AND published_at<=statement_timestamp();
CREATE VIEW reader.versions WITH (security_barrier=true) AS
 SELECT v.article_id,v.rev,v.saved_at,v.doc-'focus' AS doc
 FROM reader.articles a JOIN public.versions v ON (v.article_id,v.rev)=(a.id,a.live);
CREATE VIEW reader.published WITH (security_barrier=true) AS
 SELECT a.id,a.live,a.live_path AS path,a.published_at,
    -- The published focus text is emitted as keywords and controls snippet selection.
    (v.doc||coalesce(r.defaults,'{}'::jsonb)||coalesce(s.defaults,'{}'::jsonb)) AS doc,
    greatest(a.published_at,v.saved_at) AS updated
 FROM reader.articles a JOIN public.versions v ON (v.article_id,v.rev)=(a.id,a.live)
 LEFT JOIN public.wp_reconciliation r ON r.article_id=a.id AND a.live=1
 LEFT JOIN public.wp_search_reference s ON s.article_id=r.article_id;
CREATE VIEW reader.paths WITH (security_barrier=true) AS
 SELECT p.path,p.article_id,p.active FROM public.paths p JOIN reader.articles a ON a.id=p.article_id WHERE p.active;
CREATE VIEW reader.reader_redirects WITH (security_barrier=true) AS
 SELECT r.source,r.article_id,r.enabled FROM public.reader_redirects r JOIN reader.articles a ON a.id=r.article_id
 WHERE r.enabled AND NOT EXISTS(SELECT FROM public.paths p WHERE p.path=r.source AND p.active);
CREATE VIEW reader.public_index WITH (security_barrier=true) AS
 SELECT i.id,i.live,i.published_at,i.section,i.categories,i.byline,i.tags,i.searchable
 FROM public.reader_index i JOIN reader.articles a USING(id,live) WHERE i.published_at<=statement_timestamp();
-- Keep tag overlap and section ordering inside the barrier where the indexes
-- are usable. Check both timestamps and the exact published revision before
-- each LIMIT. An unmatched origin falls back to the latest public stories.
CREATE VIEW reader.related_picks WITH (security_barrier=true) AS
 SELECT a.id AS article_id,b.id,b.score
 FROM reader.articles a
 LEFT JOIN public.reader_index origin ON (origin.id,origin.live)=(a.id,a.live)
   AND origin.published_at<=statement_timestamp()
 CROSS JOIN LATERAL (
   WITH matches AS MATERIALIZED (
    SELECT i.id,i.live,i.published_at FROM public.reader_index i
    WHERE i.id<>a.id AND i.published_at<=statement_timestamp() AND i.tags && origin.tags
   ), picks AS (
    (SELECT m.id,1 AS score,v.published_at AS live_time
       FROM (SELECT * FROM matches ORDER BY published_at DESC,id DESC OFFSET 0) m
       CROSS JOIN LATERAL (SELECT published_at FROM reader.articles x WHERE (x.id,x.live)=(m.id,m.live) LIMIT 1) v
       ORDER BY m.published_at DESC,m.id DESC LIMIT 5)
    UNION ALL
    (SELECT i.id,2,v.published_at FROM public.reader_index i
       CROSS JOIN LATERAL (SELECT published_at FROM reader.articles x WHERE (x.id,x.live)=(i.id,i.live) LIMIT 1) v
       WHERE i.id<>a.id AND i.published_at<=statement_timestamp() AND i.section=origin.section
       ORDER BY i.published_at DESC,i.id DESC LIMIT 5)
    UNION ALL
    (SELECT i.id,3,v.published_at FROM public.reader_index i
       CROSS JOIN LATERAL (SELECT published_at FROM reader.articles x WHERE (x.id,x.live)=(i.id,i.live) LIMIT 1) v
       WHERE i.id<>a.id AND i.published_at<=statement_timestamp()
       ORDER BY i.published_at DESC,i.id DESC LIMIT 5)
   )
   SELECT c.id,min(c.score) AS score
   FROM picks c
   GROUP BY c.id,c.live_time
   ORDER BY min(c.score),c.live_time DESC,c.id DESC LIMIT 5
 ) b;
CREATE VIEW reader.reader_tags WITH (security_barrier=true) AS
 -- The index is lower-case. Keep the exact public spelling for historical tag URLs.
 -- Bound the lookups by the GIN match, then confirm the current revision by ID.
 SELECT t.slug,t.name FROM public.reader_tags t
 CROSS JOIN LATERAL (
  SELECT 1 FROM (
   SELECT id,live FROM public.reader_index i
   WHERE i.published_at<=statement_timestamp() AND i.tags @> ARRAY[lower(t.name)]
   OFFSET 0
  ) i
  CROSS JOIN LATERAL (
    SELECT id,live FROM reader.articles WHERE id=i.id AND live=i.live LIMIT 1
  ) a
  JOIN public.versions v ON (v.article_id,v.rev)=(a.id,a.live)
  WHERE v.doc->'tags' ? t.name
  LIMIT 1
 ) active;
CREATE VIEW reader.reader_authors AS SELECT path,byline,summary,desk,page_title,description FROM public.reader_authors;
CREATE VIEW reader.reader_freshness AS SELECT singleton,enabled,epoch FROM public.reader_freshness;
CREATE VIEW reader.channel_config AS SELECT singleton,profile FROM public.channel_config;
CREATE VIEW reader.info_location AS SELECT singleton,kml,modified FROM public.info_location;
CREATE VIEW reader.info_pages AS SELECT id,path,published,modified,image,contents FROM public.info_pages;
CREATE VIEW reader.publisher_identity AS SELECT singleton,profile FROM public.publisher_identity;
CREATE VIEW reader.wp_imports WITH (security_barrier=true) AS
 SELECT w.article_id,w.guid FROM public.wp_imports w JOIN reader.articles a ON a.id=w.article_id;
CREATE VIEW reader.wp_search_reference WITH (security_barrier=true) AS
 SELECT w.article_id,w.picture_hash,w.picture_path,w.picture_width,w.picture_height,w.featured
 FROM public.wp_search_reference w JOIN reader.articles a ON a.id=w.article_id AND a.live=1;
CREATE VIEW reader.wp_caption_marks WITH (security_barrier=true) AS
 SELECT f.article_id,f.token,f.caption,f.asset,f.variant,f.mark,f.start_at,f.span_len,f.href
 FROM public.wp_caption_marks f
 CROSS JOIN LATERAL (
   SELECT v.doc FROM reader.versions v WHERE v.article_id=f.article_id LIMIT 1
 ) live
 WHERE EXISTS(SELECT FROM jsonb_array_elements(live.doc->'blocks') b
   WHERE coalesce(b->>'credit','')='' AND b @> jsonb_build_object(
    'kind','image','sourceKey',f.token,'asset',f.asset,'variant',f.variant,'caption',f.caption));
CREATE VIEW reader.wp_figure_blocks WITH (security_barrier=true) AS
 SELECT f.article_id,f.token,f.parts FROM public.wp_figure_blocks f JOIN reader.versions v USING(article_id)
 WHERE (v.doc->'blocks') @> jsonb_build_array(jsonb_build_object('sourceKey',f.token));
CREATE VIEW reader.wp_videos WITH (security_barrier=true) AS
 SELECT w.article_id,w.token,w.info,w.article_ref,w.video_ref,w.original_keywords
 FROM public.wp_videos w JOIN reader.versions v USING(article_id)
 WHERE (v.doc->'blocks') @> jsonb_build_array(jsonb_build_object('kind','legacy','sourceKey',w.token));
CREATE VIEW reader.public_videos AS
 SELECT p.id,p.path,p.updated,p.published_at,w.token,w.info FROM reader.wp_videos w JOIN reader.published p ON p.id=w.article_id;
CREATE VIEW reader.feed_rules WITH (security_barrier=true) AS
 SELECT DISTINCT ON (d.article_id) d.article_id,d.version,d.live,d.at,d.mode,d.headline
 FROM public.distribution_changes d JOIN reader.articles a ON a.id=d.article_id
 ORDER BY d.article_id,d.version DESC;
CREATE VIEW reader.sitemap_entries AS
 SELECT a.id,a.live,a.live_path AS path,a.published_at,v.saved_at AS sort_time,greatest(a.published_at,v.saved_at) AS updated
 FROM reader.articles a JOIN public.versions v ON (v.article_id,v.rev)=(a.id,a.live);
CREATE VIEW reader.sitemap_byline AS
 SELECT a.path,max(p.updated) AS updated FROM reader.reader_authors a JOIN reader.public_index i USING(byline)
 JOIN reader.sitemap_entries p ON (p.id,p.live)=(i.id,i.live) GROUP BY a.path;
CREATE VIEW reader.wp_sitemap_images WITH (security_barrier=true) AS
 SELECT w.article_id,w.signature,w.images FROM public.wp_sitemap_images w JOIN reader.articles a ON a.id=w.article_id;
CREATE FUNCTION reader.sitemap_news(as_of timestamptz)
 RETURNS SETOF reader.sitemap_entries LANGUAGE sql STABLE STRICT SECURITY INVOKER AS $$
 SELECT * FROM reader.sitemap_entries
 WHERE published_at>as_of-interval '48 hours' AND published_at<=as_of
$$;
CREATE FUNCTION reader.sitemap_assets(content jsonb) RETURNS bigint[] LANGUAGE sql IMMUTABLE STRICT
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ SELECT public.sitemap_assets(content) $$;
-- Keep the index expression inside the projection. Applying a caller's
-- function above the view barrier expands every article for a short query.
-- Return IDs only, rechecking the exact public revision and both timestamps.
CREATE FUNCTION reader.reader_search(input text) RETURNS TABLE(id bigint)
 LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT i.id FROM (
   SELECT r.id,r.live FROM public.reader_index r
   WHERE char_length(input) BETWEEN 1 AND 100 AND char_length(lower(input))<=2
     AND r.published_at<=statement_timestamp()
     AND public.reader_short_terms(r.searchable) COLLATE "C" @> ARRAY[lower(input)]
   UNION ALL
   SELECT r.id,r.live FROM public.reader_index r
   WHERE char_length(input) BETWEEN 1 AND 100 AND char_length(lower(input))>2
     AND r.published_at<=statement_timestamp()
     AND r.searchable LIKE '%'||replace(replace(replace(lower(input),'!','!!'),'%','!%'),'_','!_')||'%' ESCAPE '!'
 ) i
 CROSS JOIN LATERAL (
   SELECT 1 FROM reader.articles a WHERE a.id=i.id AND a.live=i.live LIMIT 1
 ) active
$$;

-- Historical byte routes are public independently of current article membership.
-- New uploads require an active live revision, for every derivative and object.
CREATE VIEW reader.public_assets WITH (security_barrier=true) AS
 SELECT l.article_id,l.media_id FROM public.live_assets l JOIN reader.articles a ON a.id=l.article_id;
CREATE VIEW reader.media WITH (security_barrier=true) AS
 SELECT m.id,m.filename,m.digest,m.path,m.thumb,m.mime,m.width,m.height,m.alt,m.caption,m.credit,m.description,m.wp_source
 FROM public.media m WHERE m.wp_source OR EXISTS(SELECT FROM reader.public_assets a WHERE a.media_id=m.id);
CREATE VIEW reader.media_variants WITH (security_barrier=true) AS
 SELECT v.path,v.media_id,v.digest,v.mime,v.width,v.height FROM public.media_variants v
 CROSS JOIN LATERAL (SELECT 1 FROM reader.media m WHERE m.id=v.media_id LIMIT 1) active;
-- Resolve historical byte identity directly from the registered path. The
-- foreign key binds metadata to that public route, never to arbitrary uploads.
CREATE VIEW reader.wp_image_routes AS
 SELECT r.path_hash,r.path,r.object_key,r.mime,r.action,o.sha256,o.byte_count
 FROM public.wp_image_routes r LEFT JOIN public.media_objects o USING(object_key);
CREATE VIEW reader.resolved_variants AS
 SELECT media_id,path,width,height FROM reader.media_variants
 UNION ALL
 SELECT a.media_id,r.path,a.width,a.height FROM public.wp_image_owners a
 JOIN reader.wp_image_routes r USING(path_hash) WHERE a.width>0 AND a.height>0;
CREATE VIEW reader.picture_sources AS SELECT media_id,original_hash,choice_hash,width,height FROM public.picture_sources;
CREATE VIEW reader.video_files AS SELECT path,object_key FROM public.video_files;
CREATE VIEW reader.wp_static_responses AS SELECT path_hash,mime,content,sha256 FROM public.wp_static_responses;
CREATE VIEW reader.wp_offloaded AS SELECT object_key FROM public.wp_offloaded;
CREATE VIEW reader.wp_recovered AS SELECT path_hash,target_hash FROM public.wp_recovered;
CREATE VIEW reader.media_objects WITH (security_barrier=true) AS
 SELECT o.object_key,o.sha256,o.byte_count FROM public.media_objects o WHERE
 EXISTS(SELECT FROM public.wp_image_routes w WHERE w.object_key=o.object_key)
 OR EXISTS(SELECT FROM public.video_files f WHERE f.object_key=o.object_key)
 OR EXISTS(SELECT FROM reader.media m WHERE NOT m.wp_source AND m.digest=left(o.object_key,64)
           AND o.object_key IN (m.digest||'-full',m.digest||'-thumb'))
 OR EXISTS(SELECT FROM reader.media_variants v WHERE v.digest=left(o.object_key,64)
           AND o.object_key=v.digest||'-full');
CREATE VIEW reader.discussion_settings WITH (security_barrier=true) AS
 SELECT d.article_id,d.accepting FROM public.discussion_settings d JOIN reader.articles a ON a.id=d.article_id;
CREATE VIEW reader.visible_comments WITH (security_barrier=true) AS
 SELECT c.id,c.article_id,c.parent,c.author,c.content,c.posted,coalesce(p.parent,c.parent,c.id) AS root_id,
        CASE WHEN p.parent IS NOT NULL THEN 3 WHEN c.parent IS NOT NULL THEN 2 ELSE 1 END AS depth
 FROM public.reader_comments c JOIN reader.articles a ON a.id=c.article_id
 LEFT JOIN public.reader_comments p ON p.id=c.parent
 LEFT JOIN public.reader_comments g ON g.id=p.parent
 WHERE c.attachment IS NULL AND c.status='approved' AND (c.parent IS NULL OR p.status='approved')
 AND (p.parent IS NULL OR (g.status='approved' AND g.parent IS NULL));
CREATE VIEW reader.reader_comments WITH (security_barrier=true) AS
 SELECT id,article_id,parent,author,content,posted,'approved'::text AS status FROM reader.visible_comments
 UNION ALL
 SELECT c.id,c.article_id,c.parent,c.author,c.content,c.posted,c.status FROM public.reader_comments c
 JOIN reader.articles a ON a.id=c.article_id JOIN public.attachment_discussions d ON d.comment_id=c.id
 WHERE c.attachment IS NOT NULL AND c.status='approved';
CREATE VIEW reader.attachment_discussions WITH (security_barrier=true) AS
 SELECT d.comment_id,d.path,d.guid,d.feed_url,d.headline FROM public.attachment_discussions d
 JOIN reader.reader_comments c ON c.id=d.comment_id;

GRANT USAGE ON SCHEMA reader TO econ_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA reader TO econ_reader;
GRANT EXECUTE ON FUNCTION reader.reader_search(text),reader.sitemap_assets(jsonb),
 reader.sitemap_news(timestamptz) TO econ_reader;
RESET ROLE;
COMMIT;
