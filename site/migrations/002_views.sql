BEGIN;
CREATE OR REPLACE VIEW editor_rows WITH (security_invoker=true) AS
SELECT a.id, a.head AS version, a.live, a.planned, a.due, a.live_path, a.published_at, a.changed_at,
CASE WHEN a.in_trash THEN 'trash' WHEN a.planned IS NOT NULL THEN 'scheduled'
 WHEN a.live IS NOT NULL THEN 'published' ELSE 'draft' END AS status, v.doc
FROM articles a INNER JOIN versions v ON (v.article_id,v.rev)=(a.id,a.head);
CREATE OR REPLACE VIEW published WITH (security_invoker=true) AS
SELECT a.id, a.live, a.live_path AS path, a.published_at, v.doc, greatest(a.published_at,v.saved_at) AS updated
FROM articles a INNER JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live)
WHERE NOT a.in_trash AND a.published_at<=statement_timestamp();
GRANT SELECT ON editor_rows,published TO newsroom;
GRANT DELETE ON paths TO newsroom;
COMMIT;
