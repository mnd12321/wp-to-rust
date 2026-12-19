BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;

CREATE TABLE IF NOT EXISTS video_files(
 path text PRIMARY KEY CHECK(path ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[A-Za-z0-9_-]+[.]mp4$'),
 object_key text NOT NULL REFERENCES media_objects(object_key) CHECK(object_key ~ '^[a-f0-9]{64}-wp$')
);
CREATE TABLE IF NOT EXISTS wp_videos(
 article_id bigint NOT NULL REFERENCES wp_imports(article_id),
 token text NOT NULL CHECK(token ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(article_id,token),
 FOREIGN KEY(article_id,token) REFERENCES wp_blocks(article_id,token),
 poster_hash text NOT NULL REFERENCES wp_image_routes(path_hash),
 file_path text REFERENCES video_files(path),
 info jsonb NOT NULL CHECK (jsonb_typeof(info)='object' AND octet_length(info::text)<=32768 AND
   info ?& ARRAY['title','description','poster','link','caption','width','height','duration','date','author','profile','tags']
   AND (info->>'width')::integer BETWEEN 1 AND 8192 AND (info->>'height')::integer BETWEEN 1 AND 8192
   AND (info->>'duration')::integer BETWEEN 1 AND 28800
   AND jsonb_array_length(info->'tags') BETWEEN 0 AND 32
   AND (info->>'poster') ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[^/?#]+$'
   AND (info->>'profile') ~ '^https://econmingle[.]com/author/[^/?#]+/$'
   AND CASE WHEN file_path IS NULL THEN
     (info->>'link') ~ '^https://www[.]youtube[.]com/embed/[a-zA-Z0-9_-]{11}$'
   ELSE (info->>'link')='https://econmingle.com'||file_path END)
);

-- A deleted block, unpublished article or private draft cannot supply a discovery URL.
CREATE OR REPLACE VIEW public_videos WITH (security_invoker=true) AS
 SELECT p.id,p.path,p.updated,p.published_at,c.token,c.info
 FROM wp_videos c JOIN published p ON p.id=c.article_id
 WHERE (p.doc->'blocks') @> jsonb_build_array(jsonb_build_object('kind','legacy','sourceKey',c.token));
GRANT SELECT ON wp_videos,video_files,public_videos TO newsroom;
COMMIT;
