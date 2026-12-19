-- Anonymous rendered metadata is a separate import. Never change a revision,
-- its creation time, the immutable source ledger, or an editor's later draft.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;

CREATE TABLE IF NOT EXISTS wp_search_reference (
 article_id bigint PRIMARY KEY REFERENCES wp_reconciliation,
 proof text NOT NULL CHECK(proof ~ '^[0-9a-f]{64}$'),
 defaults jsonb NOT NULL CHECK(
  jsonb_typeof(defaults)='object' AND defaults-ARRAY['seoDescription','seoTitle']='{}'::jsonb
  AND defaults=jsonb_strip_nulls(defaults)
  AND (NOT defaults?'seoTitle' OR (jsonb_typeof(defaults->'seoTitle')='string'
       AND length(defaults->>'seoTitle') BETWEEN 1 AND 300))
  AND (NOT defaults?'seoDescription' OR (jsonb_typeof(defaults->'seoDescription')='string'
       AND length(defaults->>'seoDescription') BETWEEN 12 AND 1000))
  AND concat(defaults->>'seoTitle',defaults->>'seoDescription') !~* '[<>[:cntrl:]]|%[a-z_]+%|AI로\s*자동\s*요약|ai-(faq|summary|quiz)'),
 needs_review boolean NOT NULL CHECK(NOT(needs_review AND defaults?'seoDescription')),
 featured bigint REFERENCES media(id),
 picture_hash text REFERENCES wp_image_routes(path_hash),
 picture_path text CHECK(length(picture_path)<=4096 AND
  picture_path ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[^/?#\\[:space:][:cntrl:]<>"'']+$'),
 picture_width integer CHECK(picture_width BETWEEN 1 AND 65535),
 picture_height integer CHECK(picture_height BETWEEN 1 AND 65535),
 CHECK(num_nonnulls(featured,picture_hash,picture_path,picture_width,picture_height) IN (0,5)),
 CHECK(needs_review OR defaults<>'{}'::jsonb OR picture_hash IS NOT NULL)
);
GRANT SELECT ON wp_search_reference TO newsroom;
CREATE OR REPLACE TRIGGER reader_search_reference
 AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON wp_search_reference
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();

CREATE OR REPLACE VIEW wp_effective_search WITH (security_invoker=true) AS
 SELECT r.article_id,r.content_review,r.search_review OR coalesce(s.needs_review,false) AS search_review,
        CASE WHEN s.defaults IS NULL THEN r.defaults ELSE r.defaults||s.defaults END AS defaults
 FROM wp_reconciliation r LEFT JOIN wp_search_reference s USING(article_id);
GRANT SELECT ON wp_effective_search TO newsroom;

-- The imported first revision is the only one eligible for search defaults.
-- Preserve independently chosen current, public and scheduled revisions.
CREATE OR REPLACE VIEW editor_rows WITH (security_invoker=true) AS
 SELECT a.id,a.head AS version,a.live,a.planned,a.due,a.live_path,a.published_at,a.changed_at,
 CASE WHEN a.in_trash THEN 'trash' WHEN a.planned IS NOT NULL THEN 'scheduled'
 WHEN a.live IS NOT NULL THEN 'published' ELSE 'draft' END AS status,
 CASE WHEN r.defaults IS NOT NULL THEN v.doc||r.defaults ELSE v.doc END AS doc
 FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.head)
 LEFT JOIN wp_effective_search r ON r.article_id=a.id AND a.head=1 AND r.defaults<>'{}'::jsonb;
CREATE OR REPLACE VIEW published WITH (security_invoker=true) AS
 SELECT a.id,a.live,a.live_path AS path,a.published_at,
 CASE WHEN r.defaults IS NOT NULL THEN v.doc||r.defaults ELSE v.doc END AS doc,
 greatest(a.published_at,v.saved_at) AS updated
 FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live)
 LEFT JOIN wp_effective_search r ON r.article_id=a.id AND a.live=1 AND r.defaults<>'{}'::jsonb
 WHERE NOT a.in_trash AND a.published_at<=statement_timestamp();

CREATE OR REPLACE VIEW review_candidates WITH (security_invoker=true) AS
 SELECT a.id,a.head,a.live,p.path,p.published_at,p.doc,
  coalesce(p.doc->>'title',h.title) AS title,coalesce(p.doc->>'author',h.author) AS author,
  r.content_review,r.search_review,k.issues,
  a.live IS NOT NULL AND (NOT r.content_review OR jsonb_array_length(k.issues)>0) AS ready,
  encode(sha256(convert_to(jsonb_build_array(w.source_digest,r.search_review,k.issues,a.live,p.path,
   extract(epoch FROM p.published_at),extract(epoch FROM p.updated),p.doc,
   (SELECT jsonb_agg(jsonb_build_array(m.id,m.path,m.thumb,m.digest,m.version,m.width,m.height,
       m.alt,m.caption,m.credit,m.description,
       (SELECT jsonb_agg(jsonb_build_array(b.path,b.width,b.height) ORDER BY b.path,b.width,b.height)
        FROM resolved_variants b WHERE b.media_id=m.id)) ORDER BY m.id)
    FROM media m WHERE m.id=ANY(sitemap_assets(p.doc))),
   (SELECT jsonb_agg(to_jsonb(v) ORDER BY v.token) FROM wp_videos v WHERE v.article_id=a.id)
  )::text,'UTF8')),'hex') AS inputs
 FROM wp_effective_search r JOIN wp_imports w USING(article_id)
 JOIN articles a ON a.id=r.article_id JOIN desk_heads h ON h.id=a.id
 LEFT JOIN published p ON a.id=p.id
 CROSS JOIN LATERAL (
   SELECT coalesce(jsonb_agg(jsonb_build_object('number',i.ordinal,'reason',i.reason,
      'stated',i.stated,'actual',i.actual,'url',i.url,
      'retained',coalesce((p.doc->'blocks') @> jsonb_build_array(jsonb_build_object('sourceKey',i.token)),false))
      ORDER BY i.ordinal),'[]'::jsonb) AS issues
   FROM wp_review_issues i WHERE i.article_id=a.id
 ) k
 WHERE r.content_review OR r.search_review;
GRANT SELECT ON review_candidates TO newsroom;
COMMIT;
