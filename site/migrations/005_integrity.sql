BEGIN;
CREATE TABLE IF NOT EXISTS media_objects(
 object_key text PRIMARY KEY CHECK(object_key ~ '^[0-9a-f]{64}-(full|thumb)$'),
 sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 byte_count bigint NOT NULL CHECK(byte_count BETWEEN 1 AND 25165824)
);
-- Revision -> asset ID and optional historical size -> immutable storage key.
-- Editing captions must never replace the bytes for an earlier revision.
REVOKE UPDATE ON media FROM newsroom;
GRANT UPDATE(alt,caption,credit,description,version) ON media TO newsroom;
GRANT SELECT,INSERT ON media_objects TO newsroom;
CREATE OR REPLACE VIEW media_files WITH (security_invoker=true) AS
 SELECT id AS media_id,path,mime,digest||'-full' AS object_key,false AS variant FROM media
 UNION ALL SELECT id,thumb,'image/webp',digest||'-thumb',false FROM media
 UNION ALL SELECT media_id,path,mime,digest||'-full',true FROM media_variants;
GRANT SELECT ON media_files TO newsroom;
ALTER TABLE articles ADD COLUMN IF NOT EXISTS retry_at timestamptz;
COMMIT;
