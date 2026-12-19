BEGIN;
CREATE TABLE IF NOT EXISTS media_variants(
 path text PRIMARY KEY CHECK(starts_with(path,'/wp-content/uploads/')),
 media_id bigint NOT NULL REFERENCES media(id),
 digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
 mime text NOT NULL,
 width int NOT NULL CHECK(width>0), height int NOT NULL CHECK(height>0)
);
CREATE INDEX IF NOT EXISTS media_variants_parent ON media_variants(media_id);
CREATE TABLE IF NOT EXISTS wp_imports(
 article_id bigint PRIMARY KEY REFERENCES articles(id),
 guid text NOT NULL, source_digest text NOT NULL CHECK(source_digest ~ '^[0-9a-f]{64}$'),
 inserted_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT ON media_variants,wp_imports TO newsroom;
COMMIT;
