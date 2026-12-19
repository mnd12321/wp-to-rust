-- A WordPress attachment, its URLs and the bytes it owns have different identities.
-- Import writes run in a single owner transaction on the destination only.
BEGIN;
SET LOCAL lock_timeout = '4s';
DO $$
BEGIN
  IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
    RAISE EXCEPTION 'isolated destination required';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid='media'::regclass
                 AND attname='wp_source' AND NOT attisdropped) THEN
    ALTER TABLE media ADD COLUMN wp_source boolean NOT NULL DEFAULT false;
    CREATE UNIQUE INDEX media_editor_digest ON media(digest) WHERE NOT wp_source;
    CREATE UNIQUE INDEX media_editor_path ON media(path) WHERE NOT wp_source;
    ALTER TABLE media DROP CONSTRAINT media_digest_key, DROP CONSTRAINT media_path_key;
    DROP INDEX media_thumb;
    CREATE UNIQUE INDEX media_thumb ON media(thumb) WHERE NOT wp_source;
    ALTER TABLE media_objects DROP CONSTRAINT media_objects_object_key_check,
                              DROP CONSTRAINT media_objects_byte_count_check;
    ALTER TABLE media_objects ADD CONSTRAINT immutable_media_key
      CHECK (object_key ~ '^[0-9a-f]{64}-(full|thumb)$' OR object_key=sha256||'-wp'),
      ADD CONSTRAINT bounded_media_size CHECK
      (byte_count BETWEEN 1 AND CASE WHEN right(object_key,3)='-wp' THEN 67108864 ELSE 25165824 END);
  END IF;
END$$;

CREATE INDEX IF NOT EXISTS media_object_hash ON media_objects(sha256,byte_count);
CREATE TABLE IF NOT EXISTS wp_image_routes (
  path_hash text PRIMARY KEY CHECK (path_hash ~ '^[0-9a-f]{64}$'),
  path text NOT NULL UNIQUE CHECK (path ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[^/?#]+$'),
  object_key text NOT NULL REFERENCES media_objects(object_key),
  mime text NOT NULL CHECK (mime IN ('image/jpeg','image/png','image/webp','image/gif','image/avif','image/tiff')),
  action text NOT NULL CHECK (action IN ('keep','hold','original','review'))
);
CREATE INDEX IF NOT EXISTS route_by_object ON wp_image_routes(object_key);

-- A single path may also be shared by several attachment IDs or named sizes.
CREATE TABLE IF NOT EXISTS wp_image_owners (
  path_hash text NOT NULL REFERENCES wp_image_routes(path_hash),
  media_id bigint NOT NULL CHECK(media_id>0),
  kind text NOT NULL CHECK(kind ~ '^[A-Za-z0-9_:-]{1,80}$'),
  width int NOT NULL CHECK (width>=0), height int NOT NULL CHECK (height>=0),
  PRIMARY KEY(path_hash,media_id,kind)
);
CREATE INDEX IF NOT EXISTS route_by_owner ON wp_image_owners(media_id);

-- Insert only after the read-only external mount and independent recovery copy were verified.
CREATE TABLE IF NOT EXISTS wp_offloaded (
  object_key text PRIMARY KEY REFERENCES media_objects(object_key) CHECK (right(object_key,3)='-wp'),
  manifest text NOT NULL CHECK(manifest ~ '^[0-9a-f]{64}$'),
  checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE OR REPLACE VIEW resolved_variants WITH (security_invoker=true) AS
 SELECT media_id,path,width,height FROM media_variants
 UNION ALL
 SELECT a.media_id,r.path,a.width,a.height FROM wp_image_owners a
 JOIN wp_image_routes r USING(path_hash) WHERE a.width>0 AND a.height>0;

CREATE OR REPLACE VIEW media_files WITH (security_invoker=true) AS
 SELECT id AS media_id,path,mime,digest||'-full' AS object_key,false AS variant FROM media WHERE NOT wp_source
 UNION ALL SELECT id,thumb,'image/webp',digest||'-thumb',false FROM media WHERE NOT wp_source
 UNION ALL SELECT media_id,path,mime,digest||'-full',true FROM media_variants
 UNION ALL SELECT x.media_id,r.path,r.mime,r.object_key,coalesce(x.kind<>'full',true)
  FROM wp_image_routes r LEFT JOIN wp_image_owners x USING(path_hash)
 UNION ALL SELECT m.id,m.thumb,r.mime,r.object_key,false FROM media m
  JOIN wp_image_routes r ON r.path=m.thumb WHERE m.wp_source AND m.path<>m.thumb;

-- Editor clients cannot opt into the import namespace or write the route ledger.
REVOKE INSERT ON media FROM newsroom;
GRANT INSERT (id,filename,digest,path,thumb,mime,width,height,alt,caption,credit,description,created_at,version)
 ON media TO newsroom;
GRANT SELECT ON wp_image_routes,wp_image_owners,wp_offloaded,resolved_variants,media_files TO newsroom;
COMMIT;
