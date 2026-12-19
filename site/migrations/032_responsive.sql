-- A source is optional. The canonical fallback, historic route and original metadata stay intact.
BEGIN;
CREATE TABLE IF NOT EXISTS picture_sources (
 media_id bigint NOT NULL REFERENCES media(id),
 original_hash text NOT NULL REFERENCES wp_image_routes(path_hash),
 choice_hash text NOT NULL REFERENCES wp_image_routes(path_hash) CHECK(choice_hash<>original_hash),
 width integer NOT NULL CHECK(width BETWEEN 1 AND 12000),
 height integer NOT NULL CHECK(height BETWEEN 1 AND 12000),
 PRIMARY KEY(media_id,original_hash)
);
GRANT SELECT ON picture_sources TO newsroom;
CREATE OR REPLACE TRIGGER reader_side_effect
 AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON picture_sources
 FOR EACH STATEMENT EXECUTE FUNCTION reader_changed();
COMMIT;
