BEGIN;
SET LOCAL lock_timeout='5s';
-- Exact static exceptions only. They have no upload route, no active processing
-- and cannot be used to satisfy a new article's media checks.
CREATE TABLE IF NOT EXISTS wp_static_responses(
 path_hash text PRIMARY KEY CHECK(path_hash ~ '^[0-9a-f]{64}$'),
 path text UNIQUE NOT NULL CHECK(path ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[^/?#]+$'),
 mime text NOT NULL,
 content bytea NOT NULL,
 sha256 text NOT NULL CHECK(sha256=encode(sha256(content),'hex')),
 owners jsonb NOT NULL CHECK(jsonb_typeof(owners)='array'),
 CHECK((mime='image/svg+xml' AND lower(path) LIKE '%.svg' AND octet_length(content) BETWEEN 1 AND 8192)
  OR (mime='image/png' AND lower(path) LIKE '%.png' AND octet_length(content)=0))
);
GRANT SELECT ON wp_static_responses TO newsroom;
COMMIT;
