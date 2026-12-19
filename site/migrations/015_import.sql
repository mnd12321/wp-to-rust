BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
-- Missing public search defaults found after the pilot can be presented without
-- mutating any saved revision. Any later editor revision owns all of its fields.
CREATE INDEX IF NOT EXISTS media_wp_preview ON media(thumb)
 WHERE wp_source AND path<>thumb;
CREATE TABLE IF NOT EXISTS wp_reconciliation(
 article_id bigint PRIMARY KEY REFERENCES wp_imports(article_id),
 content_review boolean NOT NULL,
 search_review boolean NOT NULL,
 defaults jsonb NOT NULL CHECK(jsonb_typeof(defaults)='object'
   AND defaults-ARRAY['focus','seoDescription']='{}'::jsonb
   AND defaults=jsonb_strip_nulls(defaults)
   AND (NOT defaults?'focus' OR jsonb_typeof(defaults->'focus')='string')
   AND (NOT defaults?'seoDescription' OR jsonb_typeof(defaults->'seoDescription')='string'))
);
GRANT SELECT ON wp_reconciliation TO newsroom;
CREATE OR REPLACE VIEW editor_rows WITH (security_invoker=true) AS
 SELECT a.id,a.head AS version,a.live,a.planned,a.due,a.live_path,a.published_at,a.changed_at,
 CASE WHEN a.in_trash THEN 'trash' WHEN a.planned IS NOT NULL THEN 'scheduled'
 WHEN a.live IS NOT NULL THEN 'published' ELSE 'draft' END AS status,
 CASE WHEN r.defaults IS NOT NULL THEN v.doc||r.defaults ELSE v.doc END AS doc
 FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.head)
 LEFT JOIN wp_reconciliation r ON r.article_id=a.id AND a.head=1 AND r.defaults<>'{}'::jsonb;
CREATE OR REPLACE VIEW published WITH (security_invoker=true) AS
 SELECT a.id,a.live,a.live_path AS path,a.published_at,
 CASE WHEN r.defaults IS NOT NULL THEN v.doc||r.defaults ELSE v.doc END AS doc,
 greatest(a.published_at,v.saved_at) AS updated
 FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live)
 LEFT JOIN wp_reconciliation r ON r.article_id=a.id AND a.live=1 AND r.defaults<>'{}'::jsonb
 WHERE NOT a.in_trash AND a.published_at<=statement_timestamp();
COMMIT;
