BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
-- Only the migration owner can register a source-bound layout. No HTML, scripts
-- or dynamic fetch rules. The renderer also validates each typed part.
CREATE TABLE IF NOT EXISTS wp_figure_blocks(
 article_id bigint NOT NULL, ordinal int NOT NULL, token text NOT NULL,
 parts jsonb NOT NULL CHECK(jsonb_typeof(parts)='array' AND jsonb_array_length(parts) BETWEEN 1 AND 16
                             AND octet_length(parts::text)<=131072),
 PRIMARY KEY(article_id,token), UNIQUE(article_id,ordinal),
 FOREIGN KEY(article_id,ordinal) REFERENCES wp_review_issues,
 FOREIGN KEY(article_id,token) REFERENCES wp_blocks(article_id,token)
);
-- The old full-size PNG is missing. Retain its historical URL as an extra
-- alias of the verified full rendition from the very same attachment.
CREATE TABLE IF NOT EXISTS wp_recovered(
 path_hash text PRIMARY KEY CHECK(path_hash ~ '^[a-f0-9]{64}$'),
 path text UNIQUE NOT NULL CHECK(path ~ '^/wp-content/uploads/20[0-9]{2}/[0-9]{2}/[a-zA-Z0-9._-]+[.]png$'),
 target_hash text NOT NULL REFERENCES wp_image_routes(path_hash) CHECK(target_hash<>path_hash),
 article_id bigint NOT NULL, ordinal int NOT NULL,
 UNIQUE(article_id,ordinal),
 FOREIGN KEY(article_id,ordinal) REFERENCES wp_figure_blocks(article_id,ordinal)
);
GRANT SELECT ON wp_figure_blocks,wp_recovered TO newsroom;
COMMIT;
